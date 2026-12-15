"""Run the small Minecraft server bot."""
import asyncio
import logging
from pathlib import Path
from dotenv import load_dotenv

if __name__ == "__main__":
    load_dotenv(Path(__file__).resolve().parent / ".env")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    from mcbot.main import main
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
