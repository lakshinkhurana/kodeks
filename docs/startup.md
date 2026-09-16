# KODEKS Quick Startup

For the full detailed setup, environment configurations, and troubleshooting guide, see [docs/RUNNING.md](RUNNING.md).

## Quick Start (3 Terminals)

### 1. Backend Server (FastAPI on port 8000)
```bash
source venv/bin/activate
pip install -r requirements.txt
python3 -m uvicorn main:app --reload --port 8000
```

### 2. Frontend UI (Vite on port 5173)
```bash
cd frontend
npm install
npm run dev
```

### 3. Public Webhook Tunnel (ngrok)
```bash
ngrok http --url=peridial-inconstantly-debbi.ngrok-free.dev 8000
```

## Database (MongoDB)
Ensure MongoDB is running on port 27017, or leave `MONGODB_URI` unset in `.env` for automatic in-memory execution:
```bash
docker run -d -p 27017:27017 --name kodeks-mongo mongo:latest
```

## Run Tests
```bash
venv/bin/python -m unittest discover tests
```
