# -*- coding: utf-8 -*-
"""Modular FastAPI APIRouter package for AIMR Workbench (Breakthrough 5).

Decomposes `run_web.py` into high-cohesion, single-responsibility route modules:
  - `router_occ_cad.py`      : OpenCASCADE 3D CAD, Parametric Equations, Direct STEP Edit,
                               Closed-Loop Mechanism GCS, 3D SIMP Topology Optimization, Assemblies & Macros.
  - `router_manufacturing.py`: GD&T, GB A3 Production/Assembly Drawings, COTS, Factory Release Pack,
                               Manufacturing Primitives & B-rep DFM Audit.
  - `router_workspace.py`    : SQLite Projects, Immutable Versions, Deliveries, Artifacts, Diagnostics,
                               Onboarding, Zero-Quota Demos, SW Compat & Update Checker.
  - `router_case_language.py`: Case Library, Multi-Candidate Case Designs, FEA/Redesign Loop,
                               Disk Budget & Natural-Language Design Sessions.
  - `runtime_bridge.py`      : Late-binding runtime module bridge preserving 100% `run_web` facade
                               & test monkeypatch compatibility without circular imports.
"""
