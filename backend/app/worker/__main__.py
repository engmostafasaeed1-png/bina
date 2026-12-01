import asyncio

from app.logs import configure_logging
from app.worker.main import main

configure_logging()  # text by default; BINA_LOG_FORMAT=json for one JSON object per line
asyncio.run(main())
