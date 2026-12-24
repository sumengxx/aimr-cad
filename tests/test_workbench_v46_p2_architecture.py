# -*- coding: utf-8 -*-
"""v4.6.1 P2 Modular Architecture, Facade Compatibility & Open-Source Hygiene Tests.

Verifies:
  1. All 3 formerly monolithic modules (`occ_acceptance.py`, `gdt_engine.py`,
     `workbench_language_design.py`) are cleanly decomposed into single-responsibility
     submodules staying well below size guardrails.
  2. 100% backward-compatible facade re-exports (exact object identity between facade
     attributes and extracted submodule implementations) across both `core.*`/`drawing.*`
     and `src.*` import namespaces.
  3. Packager allowlist & security gate automatically discovers all newly split submodules
     with zero forbidden paths, zero personal paths, and zero leaked secrets.
  4. Open-source documentation (`README.md`, `CONTRIBUTING.md`, `README_WORKBENCH.md`,
     `docs/项目现状与下一步.md`) stays synchronized with the modular architecture.
"""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import package_release


class TestV46P2Architecture(unittest.TestCase):
    def test_1_monolith_line_guardrails_and_clean_dual_imports(self):
        guardrails = {
            "src/core/occ_acceptance.py": 1600,
            "src/core/occ_step_measurement.py": 800,
            "src/core/occ_req_parser.py": 1200,
            "src/core/occ_completeness_audit.py": 400,
            "src/drawing/gdt_engine.py": 800,
            "src/drawing/gb_tolerance_standards.py": 1100,
            "src/drawing/part_dim_extractor.py": 1200,
            "src/core/workbench_language_design.py": 1100,
            "src/core/language_design_facts.py": 1200,
            "src/core/language_design_search.py": 350,
            "src/core/language_design_delivery.py": 400,
        }
        for rel, max_lines in guardrails.items():
            p = ROOT / rel
            self.assertTrue(p.is_file(), f"Missing modular file: {rel}")
            n_lines = len(p.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(n_lines, max_lines, f"{rel} exceeded guardrail: {n_lines} > {max_lines}")

        mod_names = [
            "core.occ_step_measurement",
            "core.occ_req_parser",
            "core.occ_completeness_audit",
            "core.occ_acceptance",
            "drawing.gb_tolerance_standards",
            "drawing.part_dim_extractor",
            "drawing.gdt_engine",
            "core.language_design_facts",
            "core.language_design_search",
            "core.language_design_delivery",
            "core.workbench_language_design",
        ]
        for mn in mod_names:
            m1 = importlib.import_module(mn)
            m2 = importlib.import_module("src." + mn)
            self.assertIsNotNone(m1)
            self.assertIsNotNone(m2)

    def test_2_facade_reexport_identity_backward_compatibility(self):
        from core import (
            language_design_delivery,
            language_design_facts,
            language_design_search,
            occ_acceptance,
            occ_completeness_audit,
            occ_req_parser,
            occ_step_measurement,
            workbench_language_design,
        )
        from drawing import gb_tolerance_standards, gdt_engine, part_dim_extractor

        # occ_acceptance facade re-exports
        self.assertIs(occ_acceptance.measure_step_geometry, occ_step_measurement.measure_step_geometry)
        self.assertIs(occ_acceptance.extract_geometric_requirements, occ_req_parser.extract_geometric_requirements)
        self.assertIs(occ_acceptance.audit_instruction_completeness, occ_completeness_audit.audit_instruction_completeness)

        # gdt_engine facade re-exports
        self.assertIs(gdt_engine.lookup_gb1800_limit, gb_tolerance_standards.lookup_gb1800_limit)
        self.assertIs(gdt_engine.evaluate_gb1800_fit_pair, gb_tolerance_standards.evaluate_gb1800_fit_pair)
        self.assertIs(gdt_engine.resolve_material_confirmation, gb_tolerance_standards.resolve_material_confirmation)
        self.assertIs(gdt_engine.resolve_manufacturing_process_spec, gb_tolerance_standards.resolve_manufacturing_process_spec)
        self.assertIs(gdt_engine.lookup_gb1804_general_tolerance, gb_tolerance_standards.lookup_gb1804_general_tolerance)
        self.assertIs(gdt_engine.resolve_dimension_precision_policy, gb_tolerance_standards.resolve_dimension_precision_policy)
        self.assertIs(gdt_engine.classify_part_geometry, part_dim_extractor.classify_part_geometry)
        self.assertIs(gdt_engine.extract_manufacturing_dimensions, part_dim_extractor.extract_manufacturing_dimensions)
        self.assertIs(gdt_engine.audit_production_drawing_completeness, part_dim_extractor.audit_production_drawing_completeness)

        # workbench_language_design facade re-exports
        self.assertIs(workbench_language_design.extract_engineering_facts, language_design_facts.extract_engineering_facts)
        self.assertIs(workbench_language_design._classify_route, language_design_facts._classify_route)
        self.assertIs(workbench_language_design.LEVEL1_EXAMPLES, language_design_facts.LEVEL1_EXAMPLES)
        self.assertIs(workbench_language_design._expand_variants_for_bottleneck, language_design_search._expand_variants_for_bottleneck)
        self.assertIs(workbench_language_design._build_infeasibility_report, language_design_search._build_infeasibility_report)
        self.assertIs(workbench_language_design.summarize_parameter_provenance, language_design_delivery.summarize_parameter_provenance)
        self.assertIs(workbench_language_design.render_m5_report_markdown, language_design_delivery.render_m5_report_markdown)

    def test_3_packager_includes_split_modules_and_docs_are_synced_clean(self):
        rel_files = {rel for rel, _abs in package_release.collect_release_files(ROOT)}
        expected_new = {
            "src/core/occ_step_measurement.py",
            "src/core/occ_req_parser.py",
            "src/core/occ_completeness_audit.py",
            "src/drawing/gb_tolerance_standards.py",
            "src/drawing/part_dim_extractor.py",
            "src/core/language_design_facts.py",
            "src/core/language_design_search.py",
            "src/core/language_design_delivery.py",
        }
        missing = expected_new - rel_files
        self.assertEqual(missing, set(), f"Packager missed split modules: {missing}")

        issues = package_release.audit_release_entries(package_release.collect_release_files(ROOT))
        self.assertEqual(issues, [], f"Release security/privacy audit issues: {issues}")

        # Open-source docs reflect updated modular architecture and zero personal paths
        doc_checks = {
            "README.md": ("cut_sweep", "DXF", "Ollama"),
            "CONTRIBUTING.md": ("occ_step_measurement.py", "gb_tolerance_standards.py", "language_design_facts.py"),
            "README_WORKBENCH.md": ("cut_sweep", "干涉高亮", "截图 PNG"),
            "docs/项目现状与下一步.md": ("2026-12-19", "occ_step_measurement.py", "gb_tolerance_standards.py", "language_design_facts.py"),
        }
        for rel, tokens in doc_checks.items():
            text = (ROOT / rel).read_text(encoding="utf-8")
            for tok in tokens:
                self.assertIn(tok, text, f"Missing expected token {tok!r} in {rel}")
            self.assertIsNone(package_release.PERSONAL_PATH_RE.search(text), f"Personal path leaked in {rel}")


if __name__ == "__main__":
    unittest.main()
