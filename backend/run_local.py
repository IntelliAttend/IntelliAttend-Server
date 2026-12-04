import os

os.environ["FIREBASE_AUTH_EMULATOR_HOST"] = "127.0.0.1:9099"
os.environ["PYTHONIOENCODING"] = "utf-8"
import uvicorn

uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
