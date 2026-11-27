#include "frame.h"

#include <android/log.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <thread>

#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "phase0", __VA_ARGS__)

static double clockMs() {
    using namespace std::chrono;
    return duration<double, std::milli>(steady_clock::now().time_since_epoch()).count();
}

// Sleep most of the way, then spin the last 100 us so the wake-up is not at
// the mercy of the scheduler's timer slack.
static void sleepUntilMs(double t) {
    double now = clockMs();
    if (t <= now) return;
    double sleepMs = t - now;
    if (sleepMs > 0.2) {
        std::this_thread::sleep_for(std::chrono::duration<double, std::milli>(sleepMs - 0.1));
    }
    while (clockMs() < t) { /* spin */ }
}

bool FrameLoop::init(VkDevice d, VkSwapchainKHR sc, VkQueue q, uint32_t qf, float period,
                     uint32_t images) {
    dev = d;
    swapchain = sc;
    queue = q;
    tsPeriod = period;
    imageCount = images < kMaxImages ? images : kMaxImages;

    VkCommandPoolCreateInfo pci{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
    pci.queueFamilyIndex = qf;
    pci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    if (vkCreateCommandPool(dev, &pci, nullptr, &pool) != VK_SUCCESS) return false;

    VkCommandBufferAllocateInfo cbi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
    cbi.commandPool = pool;
    cbi.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cbi.commandBufferCount = 1;
    if (vkAllocateCommandBuffers(dev, &cbi, &cmd) != VK_SUCCESS) return false;

    VkFenceCreateInfo fci{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    fci.flags = VK_FENCE_CREATE_SIGNALED_BIT;   // first wait must not block
    if (vkCreateFence(dev, &fci, nullptr, &fence) != VK_SUCCESS) return false;

    VkSemaphoreCreateInfo sci{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
    if (vkCreateSemaphore(dev, &sci, nullptr, &semAcq) != VK_SUCCESS) return false;
    for (uint32_t i = 0; i < imageCount; ++i) {
        if (vkCreateSemaphore(dev, &sci, nullptr, &semDone[i]) != VK_SUCCESS) return false;
    }

    VkQueryPoolCreateInfo qpci{VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO};
    qpci.queryType = VK_QUERY_TYPE_TIMESTAMP;
    qpci.queryCount = 2;
    if (vkCreateQueryPool(dev, &qpci, nullptr, &ts) != VK_SUCCESS) return false;

    // Optional: only present if main.cpp enabled the extension at device
    // creation. vkGetDeviceProcAddr returns null otherwise, and the pacer
    // falls back to its free-running clock.
    pGetRefresh = (PFN_vkGetRefreshCycleDurationGOOGLE)
        vkGetDeviceProcAddr(dev, "vkGetRefreshCycleDurationGOOGLE");
    pGetTiming = (PFN_vkGetPastPresentationTimingGOOGLE)
        vkGetDeviceProcAddr(dev, "vkGetPastPresentationTimingGOOGLE");
    if (pGetRefresh && pGetTiming) {
        VkRefreshCycleDurationGOOGLE rc{};
        if (pGetRefresh(dev, swapchain, &rc) == VK_SUCCESS && rc.refreshDuration > 0) {
            periodNs = (int64_t)rc.refreshDuration;
            refreshMs = double(periodNs) / 1e6;
            timingOk = true;
        }
    }

    // A recreated swapchain invalidates the old grid and the query history.
    havePhase = false;
    haveGrid = false;
    havePrev = false;
    workCount = 0;
    workIdx = 0;
    lastTargetMs = 0.0;
    lastWakeMs = 0.0;
    lastSubmitMs = 0.0;

    return true;
}

void FrameLoop::shutdown() {
    if (dev == VK_NULL_HANDLE) return;
    if (ts) vkDestroyQueryPool(dev, ts, nullptr);
    if (semAcq) vkDestroySemaphore(dev, semAcq, nullptr);
    for (uint32_t i = 0; i < imageCount; ++i) {
        if (semDone[i]) vkDestroySemaphore(dev, semDone[i], nullptr);
        semDone[i] = VK_NULL_HANDLE;
    }
    imageCount = 0;
    if (fence) vkDestroyFence(dev, fence, nullptr);
    if (pool) vkDestroyCommandPool(dev, pool, nullptr);
    ts = VK_NULL_HANDLE;
    semAcq = VK_NULL_HANDLE;
    semDone[0] = semDone[1] = VK_NULL_HANDLE;
    fence = VK_NULL_HANDLE;
    pool = VK_NULL_HANDLE;
    cmd = VK_NULL_HANDLE;
}

bool FrameLoop::begin() {
    // 1 frame in flight: the previous submit must be done before we touch cmd.
    vkWaitForFences(dev, 1, &fence, VK_TRUE, UINT64_MAX);

    if (havePrev) {
        uint64_t t[2]{};
        VkResult qr = vkGetQueryPoolResults(dev, ts, 0, 2, sizeof(t), t, sizeof(uint64_t),
                                            VK_QUERY_RESULT_64_BIT);
        if (qr == VK_SUCCESS) {
            prevMs = double(t[1] - t[0]) * double(tsPeriod) / 1e6;
            havePrev = false;
            if (prevMs > 0.0) {
                workHist[workIdx] = prevMs;
                workIdx = (workIdx + 1) & 3;
                if (workCount < 4) workCount++;

                // Slip correction. If the frame that just finished was
                // submitted so late that its GPU work ended after the vsync
                // it was aimed at, it was presented one refresh later than
                // planned. Move the grid with it: the next frame must keep
                // three refreshes of spacing, otherwise the pacer catches up
                // with a 22 ms frame and the cadence reads as a stutter.
                if (lockEnabled && haveGrid && lastTargetMs > 0.0 && lastSubmitMs > 0.0) {
                    double finish = lastSubmitMs + prevMs;
                    double late = finish - lastTargetMs;
                    if (late > 0.0) {
                        int slip = (int)std::ceil(late / refreshMs);
                        if (slip > 4) {
                            haveGrid = false;      // far behind: re-anchor
                        } else {
                            nextGridMs += slip * refreshMs;
                            double wake = lastWakeMs + slip * refreshMs;
                            pacerSlips++;
                            if (pacerSlips <= 8) {
                                LOGE("pacer slip: late=%.2f slip=%d next=%.2f extra=%.2f",
                                     late, slip, nextGridMs, wake - clockMs());
                            }
                            sleepUntilMs(wake);
                        }
                    }
                }
            }
        }
    }

    VkResult r = vkAcquireNextImageKHR(dev, swapchain, UINT64_MAX, semAcq,
                                       VK_NULL_HANDLE, &imageIndex);
    if (r == VK_ERROR_OUT_OF_DATE_KHR) return false;
    if (r != VK_SUCCESS && r != VK_SUBOPTIMAL_KHR) return false;

    vkResetFences(dev, 1, &fence);

    VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    vkBeginCommandBuffer(cmd, &bi);

    vkCmdResetQueryPool(cmd, ts, 0, 2);
    vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, ts, 0);

    inFrame = true;
    return true;
}

bool FrameLoop::end() {
    if (!inFrame) return false;
    inFrame = false;

    vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, ts, 1);
    vkEndCommandBuffer(cmd);

    // Wait the acquire semaphore before TOP_OF_PIPE so the frame's first
    // timestamp is written after the image is available. With the wait at
    // COLOR_ATTACHMENT_OUTPUT the ts0->ts1 interval also counted the pacer's
    // vblank wait, which read as 25 ms of "GPU" for ~9 ms of work. There is a
    // single frame in flight, so waiting early costs no overlap.
    VkPipelineStageFlags waitStage = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;

    VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
    si.waitSemaphoreCount = 1;
    si.pWaitSemaphores = &semAcq;
    si.pWaitDstStageMask = &waitStage;
    si.commandBufferCount = 1;
    si.pCommandBuffers = &cmd;
    si.signalSemaphoreCount = 1;
    si.pSignalSemaphores = &semDone[imageIndex];

    if (vkQueueSubmit(queue, 1, &si, fence) != VK_SUCCESS) return false;
    lastSubmitMs = clockMs();
    lastTargetMs = (lockEnabled && haveGrid) ? nextGridMs : 0.0;

    VkPresentInfoKHR pi{VK_STRUCTURE_TYPE_PRESENT_INFO_KHR};
    pi.waitSemaphoreCount = 1;
    pi.pWaitSemaphores = &semDone[imageIndex];
    pi.swapchainCount = 1;
    pi.pSwapchains = &swapchain;
    pi.pImageIndices = &imageIndex;

    VkResult r = vkQueuePresentKHR(queue, &pi);
    havePrev = true;

    // Vsync lock: actualPresentTime is the CLOCK_MONOTONIC instant at which
    // the image was scanned out, i.e. the real grid the pacer has to hit.
    // Entries lag by a frame or two, so the phase is what matters here; the
    // hit rate is measured as the interval between consecutive presents.
    if (timingOk) {
        VkPastPresentationTimingGOOGLE pt[8];
        uint32_t cnt = 8;
        VkResult tr = pGetTiming(dev, swapchain, &cnt, pt);
        {
            static int probe = 0;
            if (probe < 3) {
                LOGE("timing probe: tr=%d cnt=%u pGet=%p", (int)tr, cnt, (void*)pGetTiming);
                probe++;
            }
        }
        if ((tr == VK_SUCCESS || tr == VK_INCOMPLETE) && cnt > 0) {
            double best = 0.0;
            for (uint32_t i = 0; i < cnt; ++i) {
                double ms = double(pt[i].actualPresentTime) / 1e6;
                if (ms > best) best = ms;
            }
            double now = clockMs();
            if (best > 0.0 && best <= now + 5.0 && now - best < 250.0) {
                const double R = refreshMs;
                if (havePhase) {
                    double d = best - lastPresentMs;
                    if (d > 0.0 && d < 10.0 * R && targetSlots > 0) {
                        double expect = targetSlots * R;
                        if (std::fabs(d - expect) < R * 0.5) pacerHits++;
                        else if (d > expect) pacerMisses++;
                    }
                    // A phase jump means the panel changed mode (or the grid
                    // moved): drop the anchor and re-lock on the next frame.
                    double ph = std::fmod(best, R);
                    double dp = ph - phaseMs;
                    if (dp > R * 0.5) dp -= R;
                    if (dp < -R * 0.5) dp += R;
                    if (std::fabs(dp) > R * 0.25) haveGrid = false;
                }
                lastPresentMs = best;
                phaseMs = std::fmod(best, R);
                havePhase = true;
            } else if (best > 0.0 && !clockMismatch) {
                // steady_clock is CLOCK_MONOTONIC on Android. If that ever
                // stops being true the deadline math would sleep for hours,
                // so unlock once and say why.
                clockMismatch = true;
                timingOk = false;
                LOGE("display timing: present=%.1f now=%.1f ms, clock mismatch, pacer unlocked",
                     best, now);
            }
        }
    }

    if (r == VK_ERROR_OUT_OF_DATE_KHR || r == VK_SUBOPTIMAL_KHR) return false;
    return r == VK_SUCCESS;
}

// The GPU work of one frame ends `work` ms after its submit, and the present
// is latched at the next vsync. So to land frame N on grid point G, submit at
// G - work - margin. `nextGrid` advances by a whole number of refreshes so the
// cadence stays 3:1 even if the CPU jitters inside the slot.
double FrameLoop::pacerWakeMs(double periodMs, double marginMs) {
    if (!lockEnabled || !timingOk || refreshMs <= 0.0 || !havePhase) return 0.0;

    // Slowest of the last four frames: a single fast frame must not make the
    // next one miss its slot.
    double gpu = 0.0;
    for (int i = 0; i < workCount; ++i) gpu = std::max(gpu, workHist[i]);
    if (gpu <= 0.0) return 0.0;

    // The wake is when the loop starts, not when the frame is submitted: the
    // command recording between begin() and end() runs on this thread and was
    // being left out of the budget, so the GPU actually finished ~6 ms later
    // than the pacer thought and one frame in seven missed its vsync.
    double cpu = 0.0;
    if (lastWakeMs > 0.0 && lastSubmitMs > lastWakeMs) cpu = lastSubmitMs - lastWakeMs;
    double work = gpu + cpu;
    {
        static int probe = 0;
        if (probe < 6) {
            LOGE("pacer work: gpu=%.2f cpu=%.2f total=%.2f", gpu, cpu, work);
            probe++;
        }
    }

    int slots = (int)std::lround(periodMs / refreshMs);
    if (slots < 1) slots = 1;
    targetSlots = slots;

    const double R = refreshMs;
    const double now = clockMs();
    const double earliest = now + work + marginMs;

    if (!haveGrid) {
        nextGridMs = phaseMs + std::ceil((earliest - phaseMs) / R) * R;
        haveGrid = true;
        pacerResets++;
        if (pacerResets <= 8) {
            LOGE("pacer anchor: work=%.2f margin=%.2f now2grid=%.2f slots=%d",
                 work, marginMs, nextGridMs - now, slots);
        }
    } else {
        // Advance on the calibrated period. The snap to phaseMs that used to
        // be here re-quantised the grid every frame; because phaseMs comes
        // from a callback delivered at the loop rate (not at every vsync) it
        // drifts by a fraction of a ms, and that was enough to walk the
        // target across the compositor deadline every few seconds (2R/4R
        // pairs). The period is calibrated from the same callbacks, so the
        // free-running advance stays on the grid; only a real miss re-anchors.
        double target = nextGridMs + slots * R;
        if (target < earliest) {
            // Missed: take the next reachable grid point, then resume the
            // normal spacing. One dropped slot, not a permanent shift.
            target = phaseMs + std::ceil((earliest - phaseMs) / R) * R;
        }
        nextGridMs = target;
    }

    lastWakeMs = nextGridMs - work - marginMs;
    return lastWakeMs;
}

void FrameLoop::setVsyncPhase(int64_t vsyncNs) {
    if (!timingOk || periodNs <= 0 || vsyncNs <= 0) return;

    if (lastVsyncNs <= 0 || vsyncNs - lastVsyncNs > 1000000000LL) {
        // First sample, or a gap long enough that the previous phase means
        // nothing: anchor from the absolute value.
        phaseNs = vsyncNs % periodNs;
        haveGrid = false;
    } else {
        int64_t d = vsyncNs - lastVsyncNs;
        int n = (int)std::llround(double(d) / double(periodNs));
        if (n < 1) n = 1;

        // Calibrate the period from the delta. Integer math: the callback is
        // delivered by the looper, so it may skip 2 or 3 vsyncs and the delta
        // has to be divided by the nearest whole number of periods.
        int64_t r = d / n;
        if (std::llabs(r - periodNs) < periodNs / 50) {
            periodNs += (r - periodNs) / 20;
            refreshMs = double(periodNs) / 1e6;
        }

        // Accumulate the residual, never take ns % period: with ns ~3.07e12
        // and k ~277000 periods since boot, changing periodNs by 1 ns shifts
        // the modulo by k ns, i.e. milliseconds of fake phase jump.
        int64_t res = d - int64_t(n) * periodNs;
        phaseNs = (phaseNs + res) % periodNs;
        if (phaseNs < 0) phaseNs += periodNs;
    }
    lastVsyncNs = vsyncNs;

    const double R = double(periodNs) / 1e6;
    const double ph = double(phaseNs) / 1e6;
    double dp = 0.0;
    if (havePhase) {
        dp = ph - phaseMs;
        if (dp > R * 0.5) dp -= R;
        if (dp < -R * 0.5) dp += R;
        // A jump means the panel changed mode: drop the anchor.
        if (std::fabs(dp) > R * 0.25) haveGrid = false;
    }
    {
        static int probe = 0;
        if (probe < 10) {
            LOGE("vsync: ns=%lld period=%lld phNs=%lld ph=%.3f dp=%.3f reset=%d",
                 (long long)vsyncNs, (long long)periodNs, (long long)phaseNs,
                 ph, dp, haveGrid ? 0 : 1);
            probe++;
        }
    }
    phaseMs = ph;
    havePhase = true;
}
