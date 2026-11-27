#pragma once
#include <vulkan/vulkan.h>
#include <cstdint>

// 1 frame in flight, 2 swapchain images, FIFO.
// Rationale: at 30 fps with a CPU-bound frame there is no CPU/GPU overlap to
// lose, and dropping from 2-3 frames in flight removes 33-66 ms of latency.
struct FrameLoop {
    VkDevice       dev        = VK_NULL_HANDLE;
    VkSwapchainKHR swapchain  = VK_NULL_HANDLE;
    VkQueue        queue      = VK_NULL_HANDLE;
    VkCommandPool  pool       = VK_NULL_HANDLE;
    VkCommandBuffer cmd       = VK_NULL_HANDLE;
    VkFence        fence      = VK_NULL_HANDLE;
    VkSemaphore    semAcq     = VK_NULL_HANDLE;
    // One present semaphore per swapchain image: reusing a semaphore that a
    // previous present still holds is a spec violation (and Adreno reports it).
    static constexpr uint32_t kMaxImages = 8;
    VkSemaphore    semDone[kMaxImages] = {};
    uint32_t       imageCount = 0;
    VkQueryPool    ts         = VK_NULL_HANDLE;
    float          tsPeriod   = 1.0f;

    uint32_t imageIndex = 0;
    bool     inFrame    = false;
    bool     havePrev   = false;
    double   prevMs     = 0.0;

    // ---- vsync-locked pacer (VK_GOOGLE_display_timing) -------------------
    // A free-running 33.33 ms clock against a 90 Hz panel has an arbitrary
    // phase against the 11.11 ms vsync grid: the submit lands just after the
    // deadline often enough that 39% of frames slip to a 4th refresh. The
    // extension reports the vsync at which each image was actually shown, so
    // the pacer can aim every frame at the same slot instead of guessing.
    PFN_vkGetRefreshCycleDurationGOOGLE   pGetRefresh = nullptr;
    PFN_vkGetPastPresentationTimingGOOGLE pGetTiming  = nullptr;
    bool     timingOk      = false;
    bool     lockEnabled   = true;  // debug.phase0.pacer=0 forces free-running
    bool     clockMismatch = false;
    double   refreshMs     = 0.0;
    double   phaseMs       = 0.0;   // vsync position inside the period
    double   nextGridMs    = 0.0;   // vsync the next frame should land on
    bool     havePhase     = false; // a vsync time has been observed
    bool     haveGrid      = false; // nextGridMs has been anchored
    int      targetSlots   = 0;     // refreshes per frame the pacer aims for
    double   lastPresentMs = 0.0;
    double   lastSubmitMs  = 0.0;   // vkQueueSubmit time of the last frame
    double   lastTargetMs  = 0.0;   // vsync that last frame was aimed at
    double   lastWakeMs    = 0.0;   // wake the pacer returned for this frame
    int64_t  periodNs      = 0;     // vsync period, integer ns
    int64_t  phaseNs       = 0;     // position inside the period, integer ns
    int64_t  lastVsyncNs   = 0;     // last AChoreographer frameTimeNanos
    double   workHist[4]   = {};
    int      workIdx       = 0;
    int      workCount     = 0;
    uint32_t pacerHits     = 0;
    uint32_t pacerMisses   = 0;
    uint32_t pacerResets   = 0;     // grid re-anchors
    uint32_t pacerSlips    = 0;     // frames that missed their grid point

    bool init(VkDevice d, VkSwapchainKHR sc, VkQueue q, uint32_t qf, float period,
              uint32_t images);
    void shutdown();

    // false => swapchain out of date, recreate and skip this frame
    bool begin();
    bool end();

    // Absolute time (ms, steady_clock epoch) at which the next frame must be
    // submitted, or 0 when the vsync grid is unknown and the caller should
    // fall back to its free-running clock.
    double pacerWakeMs(double periodMs, double marginMs);

    // AChoreographer frame time (CLOCK_MONOTONIC ns). Adreno exposes
    // VK_GOOGLE_display_timing but returns zero past presentations, so the
    // real vsync grid comes from here instead.
    void setVsyncPhase(int64_t vsyncNs);

    // last completed GPU frame time, ms
    double lastFrameMs() const { return prevMs; }
    bool   vsyncLocked() const { return timingOk; }
    bool   pacerActive() const { return lockEnabled && timingOk && havePhase; }
    double refreshIntervalMs() const { return refreshMs; }
};
