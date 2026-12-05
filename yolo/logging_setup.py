import logging
import sys

# these log full request URLs at DEBUG, and the RW API key is in the URL
QUIET_LOGGERS = ("urllib3", "googleapiclient.discovery_cache")


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
