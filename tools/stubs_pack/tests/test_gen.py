# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Phase 0 contributors
import sys, os, json, unittest, tempfile, subprocess
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import gen_stubs as g
IMP = [{"rva": 0x10, "dll": "a.dll", "name": "F"}]
def gen(rules, imps=IMP, **kw):
    a = dict(skip=set(), all_remaining="", allow_unmatched=False, header="runtime.h", prefix="imx_", rvafmt="%x"); a.update(kw)
    return g.generate(imps, g.parse_rules(rules), a["skip"], a["all_remaining"], a["allow_unmatched"], a["header"], a["prefix"], a["rvafmt"])
class T(unittest.TestCase):
    def bad(self, rules, **kw):
        with self.assertRaises(g.GenError): gen(rules, **kw)
    def test_unknown_kind(self): self.bad("F|zzz")
    def test_success_needs_debt(self): self.bad("F|ok0||||nota")
    def test_success_needs_note(self): self.bad("F|ok0|||deuda|")
    def test_custom_needs_ret(self): self.bad("F|custom|||deuda|n")
    def test_dup_rule(self): self.bad("F|bool0\nf|bool0")
    def test_bad_number(self): self.bad("F|custom|xyz||deuda|n")
    def test_unmatched(self): self.bad("G|bool0")
    def test_dup_rva(self): self.bad("F|bool0", imps=IMP + IMP)
    def test_allow_unmatched(self):
        _, _, _, r = gen("G|bool0", allow_unmatched=True); self.assertEqual(json.loads(r)["unmatched"], ["a.dll!F"])
    def test_all_remaining_rejects_success(self): self.bad("G|bool0", all_remaining="ok0")
    def test_all_remaining(self):
        c, *_ = gen("G|bool0", all_remaining="hr_fail"); self.assertIn("0x80004001ULL", c)
    def test_skip(self):
        _, _, _, r = gen("F|bool0", skip={0x10}); self.assertEqual(json.loads(r)["count"], 0)
    def test_deterministic(self): self.assertEqual(gen("F|bool0"), gen("F|bool0"))
    def test_rvafmt(self):
        c, *_ = gen("F|bool0", rvafmt="%08x"); self.assertIn("imx_00000010", c)
    def test_debts_reported(self):
        _, _, _, r = gen("F|ok0|||deuda|sintoma"); self.assertEqual(json.loads(r)["debts"][0]["note"], "sintoma")
    def test_cli_error_code(self):
        with tempfile.TemporaryDirectory() as d:
            [open(d+"/"+n,"w").close() or None for n in ()]; (lambda f: (f.write("X|nope"), f.close()))(open(d+"/r","w")); (lambda f: (f.write("[]"), f.close()))(open(d+"/i","w"))
            p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "gen_stubs.py"), "--imports", d + "/i", "--rules", d + "/r", "--out", d + "/o"], capture_output=True)
            self.assertEqual(p.returncode, 2)
if __name__ == "__main__": unittest.main()
