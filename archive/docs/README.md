# IntelliAttend - Server

The Server is the core backend of the IntelliAttend system, providing API endpoints (FastAPI), real-time presence management (Presence Service), and integration with Firebase/Firestore.

## 🚀 Getting Started

### Prerequisites
- Python 3.11+
- Firebase Project
- Google Cloud Service Account Key

### Installation
1. Navigate to the `backend` directory:
   ```bash
   cd backend
   ```
2. Create and activate a virtual environment:
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Configure `.env` (refer to `.env.example`).
5. Run the server:
   ```bash
   uvicorn main:app --reload
   ```

### Real-time Presence Service
The presence service is located in the `presence-service` directory. Follow the instructions within its specific directory (if applicable) for specialized setup.

## 📁 Repository Structure
- `backend/`: Python FastAPI application.
- `presence-service/`: Real-time proximity management.
- `docs/`: Comprehensive database, architecture, and setup documentation.

## 🔗 Project Context
This repository is the central hub for the multi-modular IntelliAttend system.
- [Project Overview](PROJECT_OVERVIEW.md)
- [Database Documentation](docs/DATABASE.md)
- [Setup Guide](docs/SETUP.md)
