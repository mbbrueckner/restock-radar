from .base import Source
from .eventim import Eventim
from .fansale import Fansale

# The keys are the names used in config.toml (see config.SourceName).
SOURCES: dict[str, Source] = {"eventim": Eventim(), "fansale": Fansale()}
