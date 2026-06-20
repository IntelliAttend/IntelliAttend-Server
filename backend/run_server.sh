#!/bin/bash
cd "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend /IntelliAttend-Server/backend"
source venv/bin/activate
export GRPC_ENABLE_FORK_SUPPORT=1
exec python -m gunicorn main:app -w 1 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
