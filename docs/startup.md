source venv/bin/activate
python3 -m uvicorn main:app --reload --port 8000
ngrok http --domain=peridial-inconstantly-debbi.ngrok-free.dev 8000
