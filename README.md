# Advanced Security & Attendance System

An enterprise-grade, multi-modal biometric attendance and surveillance platform. Engineered to automate identity verification, secure physical perimeters, and generate auditable payroll and security reports. Built with Python, Streamlit, YOLOv8, and InsightFace.

## System Overview

This platform operates through a dual-mode architectural design:

1. **Verify Mode (Interactive Checkpoint):** A multi-modal authentication kiosk supporting high-fidelity Facial Recognition, dynamic QR codes, and hardware RFID scans. It enforces organizational punctuality policies (Early/On-Time/Late calculations) and records precise temporal entry/exit metrics.
2. **Watch Mode (Continuous Surveillance):** A background operational loop processing real-time video feeds. It utilizes YOLOv8 for spatial human detection and DeepSORT for temporal tracking. The system proactively identifies enrolled personnel, flags unrecognized individuals, and autonomously dispatches alerts regarding suspicious loitering behaviors.

## Core Capabilities

* **Multi-Modal Verification:** Authenticate personnel seamlessly via high-dimensional facial embeddings (InsightFace 512-dim), physical RFID tokens, or generated QR matrices.
* **Intelligent Threat Detection:** Real-time spatial tracking automatically isolates, extracts, and commits new, unrecognized faces to an isolated database vault for administrative review and security auditing.
* **Automated Payroll & Digest Engine:** Aggregates raw telemetry into comprehensive Excel (`.xlsx`) payroll reports featuring embedded visual biometric proofs. Dispatches these dynamically to designated administrative endpoints via asynchronous SMTP operations.
* **Secure Identity Vault Management:** Provides an administrative dashboard to cleanly merge fractured tracking identities, resolve overlapping vectors, or execute split operations when subjects are misclassified by the hardware.
* **PII Compliance Framework:** Implements strict data governance tools capable of executing permanent, cryptographically signed, scorched-earth purges of requested physical imagery, database registries, and historical operational logs.
* **Performant Data Infrastructure:** Relies on SQLite deployed with Write-Ahead Logging (WAL) and custom NumPy array adapters, ensuring thread-safe concurrency and rapid binary embedding storage without the overhead of external database clusters. Fast vector search is handled via in-memory FAISS indexing.

## Technology Stack

* **Application Framework:** [Streamlit](https://streamlit.io/)
* **Machine Vision / AI:** OpenCV, [InsightFace](https://github.com/deepinsight/insightface) (`buffalo_l` model), [YOLOv8](https://github.com/ultralytics/ultralytics), DeepSORT
* **Data Storage & Retrieval:** SQLite (Custom Pickling, WAL), FAISS (Vector Similarity Search)
* **Task Automation:** APScheduler (Background cron execution)
* **Reporting & Formatting:** Pandas, OpenPyXL
* **Hardware Integration:** PyZbar (QR Decoding), PySerial (RFID Comms)

## Prerequisites & Dependencies

* **Python Environment:** Python 3.9 or higher.
* **Hardware Interfacing:** Operating System with valid video peripheral interfaces (e.g., DirectShow, MSMF for Windows; V4L2 for Linux).
* **Machine Learning Weights:**
  * `yolov8m.pt` (Object Detection)
  * InsightFace `buffalo_l` artifact suite (Facial Feature Extraction)
  * *Note: All appropriate model weights must be positioned within the `models/` directory prior to execution.*

## Installation & Setup

1. **Clone the Repository:**
   ```bash
   git clone [https://github.com/your-username/advanced-security-attendance.git](https://github.com/your-username/advanced-security-attendance.git)
   cd advanced-security-attendance