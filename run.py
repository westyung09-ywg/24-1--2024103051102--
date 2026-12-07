"""开发服务器入口：python run.py"""
import logging

from src.app import create_app
from src.services.archive_service import start_background_jobs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = create_app()

if __name__ == "__main__":
    start_background_jobs()
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
