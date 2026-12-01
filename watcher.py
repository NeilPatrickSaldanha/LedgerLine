import logging
import os
import time
from threading import Thread

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from pipeline import process_file

WATCH_DIR = "inbox"
POLL_INTERVAL = 1
MAX_WAIT = 60

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

class InboxHandler(FileSystemEventHandler):
    def on_created(self, event):
        if event.is_directory:
            return
        Thread(target=self._wait_for_stable, args=(event.src_path,), daemon=True).start()

    def _wait_for_stable(self, path):
        elapsed = 0
        last_size = -1
        stable_count = 0

        while elapsed < MAX_WAIT:
            try:
                current_size = os.path.getsize(path)
            except OSError:
                return

            if current_size == last_size:
                stable_count += 1
            else:
                stable_count = 0
            last_size = current_size

            if stable_count >= 2:
                filename = os.path.basename(path)
                timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
                logger.info(
                    "File stabilized: filename=%s path=%s timestamp=%s",
                    filename,
                    path,
                    timestamp,
                )

                # Run the full pipeline on the file. A try/except means one
                # bad file can never kill the watcher.
                try:
                    process_file(path)
                except Exception:
                    logger.exception("Pipeline crashed on %s", path)
                return

            time.sleep(POLL_INTERVAL)
            elapsed += POLL_INTERVAL

        logger.warning("File never stabilized within %ss: %s", MAX_WAIT, path)


def main():
    os.makedirs(WATCH_DIR, exist_ok=True)

    event_handler = InboxHandler()
    observer = Observer()
    observer.schedule(event_handler, WATCH_DIR, recursive=False)
    observer.start()

    logger.info("Watching %s for new files...", WATCH_DIR)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()


if __name__ == "__main__":
    main()
