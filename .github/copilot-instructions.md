Purpose
-------
This file is a short, practical reference for AI coding agents to be productive in this repository. It highlights the big-picture architecture, run/debug workflows, important file locations, and project-specific conventions discovered in the codebase.

Quick start (developer)
-----------------------
- Recommended Python: 3.9 (this repo bundles a dlib wheel for cp39/windows). Create a venv and install requirements:
  - Windows PowerShell example:
    - python -m venv .venv; .venv\Scripts\Activate.ps1; python -m pip install -r requirements.txt
  - Run the app UI:
    - streamlit run app.py
  - Camera smoke-test:
    - python test_cam.py

High-level architecture (big picture)
-------------------------------------
- UI: Streamlit pages under `pages/` — `app.py` initializes the session and links the pages (Verify, Watch, All Faces Manager).
- Core services: `core/` contains camera loops, model wrappers, DB and indexing logic (e.g. `core/indexer.py`, `core/embeddings.py`, `core/face_id.py`, `core/detector.py`, `core/database.py`). These are single-process modules and intended to be cached in Streamlit session state.
- Business services: `services/` holds higher-level features (attendance, security, analytics, notifications, face_registry). Prefer to change business rules here.
- Data + models: runtime data lives under `data/` and `photos/`; models are expected in `models/` (examples: `yolov8s.pt`, `face_detection_yunet_2023mar.onnx`). The code uses paths from `config/settings.py` (BASE_DIR, DATA_DIR, PHOTOS_DIR).
- Background jobs: `core/scheduler.py` configures APScheduler to run nightly reindex/purge/digest jobs (reindex 02:00, purge 02:15, digest 19:00).

Important files & patterns (quick links)
---------------------------------------
- `app.py` — app entry; calls `core.database.init_all()` and `core.scheduler.start_scheduler()` and sets `st.session_state` defaults.
- `config/settings.py` — canonical default config and canonical paths (DATA_DIR, REGISTRY_DB, PHOTOS_DIR). Use this file to read/write project-wide defaults.
- `pages/2_🔍_Watch_Mode.py` — useful example of model usage and session-state patterns (InsightFace, YOLO, DeepSort). It shows how embeddings are compared using NumPy:
  - scores = known_embs @ q; best_idx = np.argmax(scores)
- `core/indexer.py` & `faiss/` — face indexing and FAISS integration. Index rebuild is invoked by scheduler.
- `core/notifications.py` and `services/*` — how alerts/digests are sent; useful when adding new notification types.
- Database files: `data/faces_registry.db`, `data/attendance.db`, `data/security_events.db` — `REGISTRY_DB` path is defined in `config/settings.py`.

Repo-specific conventions & gotchas
---------------------------------
- Streamlit session-state is used to cache heavy objects (models, video `cap`, trackers). When editing pages, prefer reusing `st.session_state` keys instead of reloading models every run.
- Embeddings are stored as pickled blobs in `faces_registry.db` (table `faces_registry`). Embeddings are normalized (L2) before indexing and comparison. Follow the same shape and normalization convention.
- Face matching uses NumPy cosine-sim via a matrix multiply (`known_embs @ q`) in many places — keep that pattern to avoid adding FAISS unless necessary.
- Models are loaded from `models/` (local copy of YOLO and InsightFace). If missing, the UI warns; do not hardcode external downloads — prefer placing models in `models/`.
- File comments include Bengali notes; code remains standard Python — search for English symbols and function names when tracing logic.

Debugging & developer workflows
------------------------------
- Start UI: `streamlit run app.py` (PowerShell). Use the built-in Streamlit UI to test pages and interactive flows.
- Camera & model debugging: `test_cam.py` is a quick way to validate camera + OpenCV setup.
- Scheduler: `core/scheduler.py` uses APScheduler (BackgroundScheduler). For local testing call `start_scheduler()` or run the app and observe scheduled jobs in process logs.
- Logs: app-level logging writes to `logs/app.log` (see `config/settings.py`). Use this file for operational debugging.

Suggested small tasks for PRs (where to add improvements)
-------------------------------------------------------
- Add a small unit test that validates `load_face_registry()` reads `data/faces_registry.db` correctly.
- Add a short README in `models/` listing expected model filenames and minimum versions.
- Add a small health-check endpoint or Streamlit page that confirms model load times, DB access, and free disk space (the code already uses `core/health.py` as helper).

If you need more context
-----------------------
- Inspect `pages/` for UI-driven behavior and how pages read `st.session_state` keys. Key pages: `pages/1_✅_Verify_Mode.py`, `pages/2_🔍_Watch_Mode.py`, `pages/3_🗂️_All_Faces_Manager.py`.
- Look at `core/` to trace data flows (capture -> detector -> embedder -> registry/indexer -> notifications).

Questions for maintainers
------------------------
- Preferred Python versions to support beyond cp39? (repo bundles a cp39 dlib wheel.)
- Are there CI tests or a recommended dev container for reproducible local installs?

If this guidance missed anything you'd like prioritized, tell me and I'll iterate.
