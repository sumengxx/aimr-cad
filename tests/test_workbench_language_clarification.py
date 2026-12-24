"""Offline R3/R4 checks. Exercise the real session store with a temporary data root."""
import os
from pathlib import Path
import site
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
from core import workbench_language_design as lang


def values(s, bucket):
    return {k: item["value"] for k, item in s["confirmed_requirements"].get(bucket, {}).items()}


def missing(s):
    return [q["key"] for q in s["missing_questions"]]


class LanguageClarificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"AIMR_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def start(self, text):
        return lang.create_language_session(text, sessions_dir=self.root)

    def reply(self, s, text="", **form):
        return lang.answer_clarification(s["session_id"], answer_text=text,
                                           structured_answers=form, sessions_dir=self.root)

    def test_compact_chinese_codes_and_identifier_boundaries(self):
        for text in ("选用6206轴承，配合H7/k6，采用4个M8螺栓", "选用 6206 轴承，配合 H7/k6，采用 4 × M8 螺栓",
                     "选用６２０６轴承，配合Ｈ７／ｋ６，采用４×Ｍ８螺栓"):
            with self.subTest(text=text):
                result = lang.extract_engineering_facts(text, case_id="bolted_flange_coupling")
                self.assertEqual(values({"confirmed_requirements": result}, "interface"),
                                 {"bearing_code": "6206", "fit_code": "H7/k6", "bolt_spec": "M8", "bolt_count": 4})
        for text in ("径向力6206N", "编号162061，型号XM8A，AH7/k66B", "额定转速6206 rpm", "6206 N的载荷", "轴承62060"):
            self.assertFalse(lang.extract_engineering_facts(text).get("interface"), text)

    def test_compact_assembly_and_units(self):
        s = self.start("设计一套带6206轴承的立式支承座与传动轴3件总成，45钢调质，扭矩50000N·mm、径向力3.5kN")
        self.assertEqual(s["status"], "ready_to_optimize")
        self.assertEqual(values(s, "loads"), {"torque_nm": 50, "radial_load_n": 3500})
        self.assertEqual(values(s, "interface")["bearing_code"], "6206")

    def test_metric_length_preserves_the_quote(self):
        for unit in ("85mm", "8.5 cm", "0.085m", "85毫米", "8.5厘米", "0.085米"):
            with self.subTest(unit=unit):
                s = self.start("悬臂安装支座伸出" + unit + "，承重180kg，Q235B")
                self.assertEqual(values(s, "interface")["arm_reach"], 85)
                self.assertIn(unit, s["confirmed_requirements"]["interface"]["arm_reach"]["quote"])
        for unit in ("2mil", "2mm/s", "2m²"):
            self.assertIn("arm_reach", missing(self.start("悬臂安装支座伸出" + unit)))

    def test_unit_chips_are_numeric_and_structured_turns_are_recorded(self):
        s = self.start("壁挂悬臂支架")
        s = self.reply(s, **{"loads.vertical_load_n": "180 kg", "interface.arm_reach": "8.5cm"})
        self.assertEqual(missing(s), ["material_id"])
        self.assertEqual(values(s, "loads")["vertical_load_n"], 1765.2)
        self.assertEqual(values(s, "interface")["arm_reach"], 85)
        s = self.reply(s, **{"meta.material_id": "Q235B 钢"})
        self.assertEqual(missing(s), [])
        self.assertEqual([h["turn"] for h in s["clarification_history"]], [1, 2, 3])
        self.assertEqual(s["requirement_ledger"][-1]["turn"], 3)

    def test_short_answers_follow_the_remaining_questions(self):
        s = self.start("壁挂悬臂支架")
        s = self.reply(s, "85")
        self.assertEqual(missing(s), ["vertical_load_n", "arm_reach", "material_id"])
        s = self.reply(s, "1.8kN")
        self.assertEqual(missing(s), ["arm_reach", "material_id"])
        s = self.reply(s, "6061-T6")
        self.assertEqual(missing(s), ["arm_reach"])
        s = self.reply(s, "85")
        self.assertEqual(s["status"], "ready_to_optimize")
        self.assertEqual(values(s, "interface")["arm_reach"], 85)
        s = self.reply(s, "伸出改为9厘米")
        self.assertEqual(values(s, "interface")["arm_reach"], 90)
        self.assertEqual(values(s, "loads")["vertical_load_n"], 1800)
        self.assertEqual(missing(s), [])

    def test_speed_and_power_split_across_turns(self):
        for first, second, key in (("3千瓦", "960转/分", "speed_rpm"), ("960rpm", "3000W", "power_kw")):
            with self.subTest(first=first):
                s = self.start("传动轴，6206轴承，45钢，电机" + first)
                self.assertEqual(missing(s), [key])
                s = self.reply(s, second)
                self.assertEqual(missing(s), [])
                self.assertEqual(values(s, "loads")["torque_nm"], 29.84)
                s = self.reply(s, "转速改成1500rpm")
                self.assertEqual(values(s, "loads")["torque_nm"], 19.1)
                s = self.reply(s, "扭矩改为28牛米")
                self.assertEqual(values(s, "loads")["torque_nm"], 28)

    def test_bearing_options_need_a_choice_then_only_remaining_fields(self):
        s = self.start("设计一个轴承座，6205或6206轴承，HT250")
        self.assertIn("bearing_code", missing(s))
        self.assertEqual(next(q for q in s["missing_questions"] if q["key"] == "bearing_code")["suggestions"],
                         ["6205", "6206"])
        s = self.reply(s, "选6206")
        self.assertEqual(missing(s), ["radial_load_n"])
        s = self.reply(s, "3.5kN")
        self.assertEqual(values(s, "loads")["radial_load_n"], 3500)
        self.assertEqual(missing(s), [])
        s = self.reply(s, "轴承由6206改为6205")
        self.assertEqual(values(s, "interface")["bearing_code"], "6205")

    def test_invalid_form_does_not_freeze_or_persist(self):
        s = self.start("悬臂安装支座")
        for k, v in [("loads.vertical_load_n", "85 mm"), ("interface.arm_reach", "nan"),
                     ("interface.arm_reach", "-4"), ("meta.material_id", "未知"),
                     ("loads.vertical_load_n", "0"), ("loads.vertical_load_n", "1e999")]:
            with self.subTest(k=k, v=v), self.assertRaises(ValueError):
                self.reply(s, **{k: v})
        self.assertEqual(lang.load_language_session(s["session_id"], sessions_dir=self.root), s)

    def test_numbers_are_not_material_grades_and_zero_load_needs_clarification(self):
        for quantity in ("304kg", "304 千克", "6061N", "1304 N"):
            s = self.start("壁挂悬臂支架，伸出85mm，承重" + quantity)
            self.assertEqual(missing(s), ["material_id"], quantity)
        s = self.start("壁挂悬臂支架，伸出85mm，承重0kg，铝制")
        self.assertEqual(missing(s), ["vertical_load_n"])
        self.assertEqual(values(self.start("轴承座，304不锈钢"), "meta")["material_id"], "304")

    def test_conflicting_form_and_text_cannot_overwrite_the_ledger(self):
        s = self.start("壁挂悬臂支架")
        with self.assertRaisesRegex(ValueError, "冲突"):
            self.reply(s, "悬臂伸出85mm", **{"interface.arm_reach": "90 mm"})
        self.assertEqual(lang.load_language_session(s["session_id"], sessions_dir=self.root), s)

    def test_a_route_choice_recovers_known_parameters(self):
        s = self.start("做一个零件，载荷3500N，HT250")
        self.assertEqual(missing(s), ["case_id"])
        s = self.reply(s, **{"route.case_id": "bearing_pedestal_block"})
        self.assertEqual(values(s, "loads")["radial_load_n"], 3500)
        self.assertNotIn("vertical_load_n", values(s, "loads"))
        self.assertEqual(missing(s), ["bearing_code"])

    def test_default_confirmation_does_not_pick_between_user_alternatives(self):
        s = self.start("轴承座用6205或6206，径向力3500N，HT250")
        with self.assertRaisesRegex(ValueError, "未澄清"):
            lang.run_language_optimization(s["session_id"], allow_assumptions=True,
                                           sessions_dir=self.root, designs_dir=self.root / "plans")
        s = lang.load_language_session(s["session_id"], sessions_dir=self.root)
        self.assertEqual(missing(s), ["bearing_code"])
        self.assertNotIn("bearing_code", values(s, "interface"))

    def test_all_standard_question_chips_are_valid_inputs(self):
        for case, questions in lang._CASE_CRITICAL_QUESTIONS.items():
            for q in questions:
                for label in q["suggestions"]:
                    with self.subTest(case=case, label=label):
                        value = lang._form_fact(q["bucket"], q["key"], label, case)
                        if q["bucket"] == "loads" or q["key"] == "arm_reach":
                            self.assertIsInstance(value, (float, int))
                            self.assertGreater(value, 0)

    def test_question_and_suggestions_match_open_domain_interface(self):
        for label, key, answer, expected in (
            ("液压管夹固定座", "clamp_d_mm", "3.2cm", 32),
            ("3件式U型双耳铰链机构总成", "pin_d_mm", "销轴 Ø16 mm", 16),
            ("2件式精密直线导轨与滑块小车移动总成", "rail_len_mm", "导轨长 180 mm 行程 90 mm", 180),
            ("电机座-刚性联轴器-从动轴传动总成", "shaft_d_mm", "轴径 Ø20 mm", 20),
            ("阶梯齿轮坯", "od_mm", "外径 Ø110 轴孔 Ø28", 110),
        ):
            with self.subTest(key=key):
                s = self.start("设计" + label + "，承受1200 N，45钢调质")
                self.assertEqual(missing(s), [key])
                s = self.reply(s, **{"open_domain." + key: answer})
                self.assertEqual(values(s, "open_domain")[key], expected)
                self.assertEqual(missing(s), [])

    def test_torque_form_can_receive_partial_motor_data_or_direct_torque(self):
        s = self.start("传动轴，45钢，6206轴承")
        s = self.reply(s, **{"loads.torque_nm": "3 kW"})
        self.assertEqual(missing(s), ["speed_rpm"])
        s = self.reply(s, **{"drive.speed_rpm": "45 N·m"})
        self.assertEqual(values(s, "loads")["torque_nm"], 45)
        self.assertEqual(missing(s), [])
        s = self.reply(self.start("传动轴，45钢，6206轴承"), **{"loads.torque_nm": "3 kW 960 rpm"})
        self.assertEqual(values(s, "loads")["torque_nm"], 29.84)
        s = self.reply(s, "转速改为1500转/分")
        self.assertEqual(values(s, "loads")["torque_nm"], 19.1)

    def test_user_can_correct_an_infeasible_design_without_reusing_it(self):
        s = self.start("悬臂安装支座，伸出85mm，承重180kg，Q235B")
        s.update(status="infeasible", final_design_id="old", infeasibility_report={"reason": "prior"})
        lang.save_language_session(s, sessions_dir=self.root)
        result = self.reply(s, "伸出改为70 mm")
        self.assertEqual(result["status"], "ready_to_optimize")
        self.assertIsNone(result["final_design_id"])
        self.assertIsNone(result["infeasibility_report"])
        self.assertEqual(result["prior_design_ids"], ["old"])

    def test_bearing_validation_and_partially_known_drive_form(self):
        s = self.start("传动轴，45钢，电机功率3kW")
        with self.assertRaises(ValueError):
            self.reply(s, **{"interface.bearing_code": "9999"})
        s = self.reply(s, **{"interface.bearing_code": "6206", "drive.speed_rpm": "960 rpm"})
        self.assertEqual(values(s, "loads")["torque_nm"], 29.84)
        self.assertEqual(missing(s), [])


if __name__ == "__main__":
    unittest.main()
