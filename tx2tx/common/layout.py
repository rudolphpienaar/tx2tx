"""Where a client screen sits relative to the server screen.

Key components:
    - ClientPosition: the compass position of a client screen.

Typical usage:
    position = ClientPosition(config.server.clientPosition)

Dependencies:
    Standard library only. The values are the spellings accepted for
    ``server.client_position`` in ``config.yml``.
"""

from __future__ import annotations

from enum import Enum


class ClientPosition(Enum):
    """Compass position of a client screen relative to the server screen.

    Attributes:
        NORTH: Above the server screen.
        NORTHEAST: Above and to the right.
        EAST: To the right.
        SOUTHEAST: Below and to the right.
        SOUTH: Below.
        SOUTHWEST: Below and to the left.
        WEST: To the left.
        NORTHWEST: Above and to the left.

    Example:
        >>> ClientPosition("west")
        <ClientPosition.WEST: 'west'>
    """

    NORTH = "north"
    NORTHEAST = "northeast"
    EAST = "east"
    SOUTHEAST = "southeast"
    SOUTH = "south"
    SOUTHWEST = "southwest"
    WEST = "west"
    NORTHWEST = "northwest"
