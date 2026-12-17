"""
Model Protocols
===============

- ``DomainModelProtocol`` (domain_model_protocol.py): the structural contract every
  stored model satisfies, which the generic backend and services bound their model
  type by.
"""

from .domain_model_protocol import DomainModelProtocol

__all__ = [
    "DomainModelProtocol",
]
