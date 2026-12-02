"""Corollary: an AI research agent for scientific discovery, from Python.

    from corollary import Corollary

    client = Corollary()   # reads COROLLARY_API_KEY
    run = client.run_model("esmfold2", sequence="MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ")

Documentation: https://corollary-labs.com/developers
"""

from .client import ACTIVE, Corollary, CorollaryError, Event

__all__ = ["ACTIVE", "Corollary", "CorollaryError", "Event"]
__version__ = "0.1.0"
