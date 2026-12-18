"""Screen layout management and coordinate transformation"""

from __future__ import annotations

import logging
from enum import Enum

from tx2tx.common.types import Direction, Position, Screen, ScreenTransition

logger = logging.getLogger(__name__)

# Cursor entry margin: position cursor this many pixels inside the screen edge
# to avoid immediate boundary detection and ping-pong loops
# Must be large enough to prevent velocity from triggering re-detection
ENTRY_MARGIN_PIXELS = 50


class ClientPosition(Enum):
    """Position of client screen relative to server"""

    NORTH = "north"
    NORTHEAST = "northeast"
    EAST = "east"
    SOUTHEAST = "southeast"
    SOUTH = "south"
    SOUTHWEST = "southwest"
    WEST = "west"
    NORTHWEST = "northwest"


class ScreenLayout:
    """Manages screen layout and coordinate transformations between server and client"""

    def __init__(self, clientPosition: ClientPosition) -> None:
        """Initialize screen layout

        Args:
            clientPosition: clientPosition value.

        Returns:
            Result value.
        """
        self._clientPosition = clientPosition

    @property
    def clientPosition(self) -> ClientPosition:
        """Get configured client position

        Args:
            None.

        Returns:
            Result value.
        """
        """Get configured client position"""
        return self._clientPosition

    def clientTransition_check(self, serverEdge: Direction) -> bool:
        """Determine if crossing this server edge should trigger transition to client

        Args:
            serverEdge: Which edge of server screen was crossed

        Returns:
            True if this edge leads to the configured client position
        """
        # Map server edges to client positions
        edgeToPosition = {
            Direction.LEFT: ClientPosition.WEST,
            Direction.RIGHT: ClientPosition.EAST,
            Direction.TOP: ClientPosition.NORTH,
            Direction.BOTTOM: ClientPosition.SOUTH,
        }

        # For now, only cardinal directions supported
        # Future: add diagonal support with edge region detection
        return edgeToPosition.get(serverEdge) == self._clientPosition

    def clientEntryEdge_get(self) -> Direction:
        """Get which edge the client should enter from based on client position

        Args:
            None.

        Returns:
            Result value.
        """
        # Client at WEST enters from RIGHT edge
        # Client at EAST enters from LEFT edge, etc.
        positionToEntryEdge = {
            ClientPosition.WEST: Direction.RIGHT,
            ClientPosition.EAST: Direction.LEFT,
            ClientPosition.NORTH: Direction.BOTTOM,
            ClientPosition.SOUTH: Direction.TOP,
            # Diagonals (future):
            ClientPosition.NORTHWEST: Direction.BOTTOM,  # Could be BOTTOM or RIGHT
            ClientPosition.NORTHEAST: Direction.BOTTOM,  # Could be BOTTOM or LEFT
            ClientPosition.SOUTHWEST: Direction.TOP,  # Could be TOP or RIGHT
            ClientPosition.SOUTHEAST: Direction.TOP,  # Could be TOP or LEFT
        }
        return positionToEntryEdge[self._clientPosition]

    def serverReentryEdge_get(self) -> Direction:
        """Get which edge the server should be re-entered from when client exits

        Args:
            None.

        Returns:
            Result value.
        """
        # Client at WEST → server re-enters from LEFT
        # Client at EAST → server re-enters from RIGHT, etc.
        positionToReentryEdge = {
            ClientPosition.WEST: Direction.LEFT,
            ClientPosition.EAST: Direction.RIGHT,
            ClientPosition.NORTH: Direction.TOP,
            ClientPosition.SOUTH: Direction.BOTTOM,
            # Diagonals (future):
            ClientPosition.NORTHWEST: Direction.LEFT,  # Could be LEFT or TOP
            ClientPosition.NORTHEAST: Direction.RIGHT,  # Could be RIGHT or TOP
            ClientPosition.SOUTHWEST: Direction.LEFT,  # Could be LEFT or BOTTOM
            ClientPosition.SOUTHEAST: Direction.RIGHT,  # Could be RIGHT or BOTTOM
        }
        return positionToReentryEdge[self._clientPosition]

    def coordinatesToClient_transform(
        self,
        serverTransition: ScreenTransition,
        serverGeometry: Screen,
        clientGeometry: Screen,
    ) -> ScreenTransition:
        """Transform server exit coordinates to client entry coordinates

        Args:
            serverTransition: Server boundary crossing details
            serverGeometry: Server screen dimensions
            clientGeometry: Client screen dimensions

        Returns:
            Transformed transition for client entry

        Raises:
            ValueError: If screen geometries are invalid (zero or negative dimensions)
        """
        logger.info(
            f"[COORD XFORM → CLIENT] Input: server_exit={serverTransition.direction.value} "
            f"pos=({serverTransition.position.x}, {serverTransition.position.y}) "
            f"server_geom={serverGeometry.width}x{serverGeometry.height} "
            f"client_geom={clientGeometry.width}x{clientGeometry.height} "
            f"client_pos={self._clientPosition.value}"
        )

        # Validate screen geometries
        if serverGeometry.height <= 0 or serverGeometry.width <= 0:
            raise ValueError(
                f"Invalid server geometry: {serverGeometry.width}x{serverGeometry.height}"
            )
        if clientGeometry.height <= 0 or clientGeometry.width <= 0:
            raise ValueError(
                f"Invalid client geometry: {clientGeometry.width}x{clientGeometry.height}"
            )

        # Determine client entry edge
        clientEntryEdge = self.clientEntryEdge_get()
        logger.info(f"[COORD XFORM → CLIENT] Calculated client_entry_edge={clientEntryEdge.value}")

        # Calculate client entry position
        if self._clientPosition in (ClientPosition.WEST, ClientPosition.EAST):
            # Horizontal transition: scale Y coordinate
            scale = clientGeometry.height / serverGeometry.height
            clientY = int(serverTransition.position.y * scale)
            clientYClamped = max(0, min(clientY, clientGeometry.height - 1))

            # Client X depends on entry edge
            # Position cursor INSIDE screen by ENTRY_MARGIN_PIXELS to avoid immediate re-detection
            if clientEntryEdge == Direction.LEFT:
                clientX = ENTRY_MARGIN_PIXELS
            else:  # Direction.RIGHT
                clientX = clientGeometry.width - 1 - ENTRY_MARGIN_PIXELS

            logger.info(
                f"[COORD XFORM → CLIENT] Horizontal: scale={scale:.4f} "
                f"server_y={serverTransition.position.y} → client_y={clientY} (clamped={clientYClamped}) "
                f"client_x={clientX} (edge={clientEntryEdge.value}, margin={ENTRY_MARGIN_PIXELS}px)"
            )

            clientPos = Position(x=clientX, y=clientYClamped)

        elif self._clientPosition in (ClientPosition.NORTH, ClientPosition.SOUTH):
            # Vertical transition: scale X coordinate
            scale = clientGeometry.width / serverGeometry.width
            clientX = int(serverTransition.position.x * scale)
            clientXClamped = max(0, min(clientX, clientGeometry.width - 1))

            # Client Y depends on entry edge
            # Position cursor INSIDE screen by ENTRY_MARGIN_PIXELS to avoid immediate re-detection
            if clientEntryEdge == Direction.TOP:
                clientY = ENTRY_MARGIN_PIXELS
            else:  # Direction.BOTTOM
                clientY = clientGeometry.height - 1 - ENTRY_MARGIN_PIXELS

            logger.info(
                f"[COORD XFORM → CLIENT] Vertical: scale={scale:.4f} "
                f"server_x={serverTransition.position.x} → client_x={clientX} (clamped={clientXClamped}) "
                f"client_y={clientY} (edge={clientEntryEdge.value}, margin={ENTRY_MARGIN_PIXELS}px)"
            )

            clientPos = Position(x=clientXClamped, y=clientY)

        else:
            # Diagonal positions (future): need more complex logic
            # For now, treat as cardinal direction
            raise NotImplementedError(f"Diagonal position {self._clientPosition} not yet supported")

        result = ScreenTransition(direction=clientEntryEdge, position=clientPos)
        logger.info(
            f"[COORD XFORM → CLIENT] Output: client_entry={result.direction.value} "
            f"pos=({result.position.x}, {result.position.y})"
        )
        return result

    def coordinatesToServer_transform(
        self,
        clientTransition: ScreenTransition,
        clientGeometry: Screen,
        serverGeometry: Screen,
    ) -> ScreenTransition:
        """Transform client exit coordinates to server re-entry coordinates

        Args:
            clientTransition: Client boundary crossing details
            clientGeometry: Client screen dimensions
            serverGeometry: Server screen dimensions

        Returns:
            Transformed transition for server re-entry

        Raises:
            ValueError: If screen geometries are invalid (zero or negative dimensions)
        """
        logger.info(
            f"[COORD XFORM → SERVER] Input: client_exit={clientTransition.direction.value} "
            f"pos=({clientTransition.position.x}, {clientTransition.position.y}) "
            f"client_geom={clientGeometry.width}x{clientGeometry.height} "
            f"server_geom={serverGeometry.width}x{serverGeometry.height} "
            f"client_pos={self._clientPosition.value}"
        )

        # Validate screen geometries
        if serverGeometry.height <= 0 or serverGeometry.width <= 0:
            raise ValueError(
                f"Invalid server geometry: {serverGeometry.width}x{serverGeometry.height}"
            )
        if clientGeometry.height <= 0 or clientGeometry.width <= 0:
            raise ValueError(
                f"Invalid client geometry: {clientGeometry.width}x{clientGeometry.height}"
            )

        # Determine server re-entry edge
        serverReentryEdge = self.serverReentryEdge_get()
        logger.info(
            f"[COORD XFORM → SERVER] Calculated server_reentry_edge={serverReentryEdge.value}"
        )

        # Calculate server re-entry position (inverse of to_client transform)
        if self._clientPosition in (ClientPosition.WEST, ClientPosition.EAST):
            # Horizontal transition: scale Y coordinate back
            scale = serverGeometry.height / clientGeometry.height
            serverY = int(clientTransition.position.y * scale)
            serverYClamped = max(0, min(serverY, serverGeometry.height - 1))

            # Server X depends on re-entry edge
            # Position cursor INSIDE screen by ENTRY_MARGIN_PIXELS to avoid immediate re-detection
            if serverReentryEdge == Direction.LEFT:
                serverX = ENTRY_MARGIN_PIXELS
            else:  # Direction.RIGHT
                serverX = serverGeometry.width - 1 - ENTRY_MARGIN_PIXELS

            logger.info(
                f"[COORD XFORM → SERVER] Horizontal: scale={scale:.4f} "
                f"client_y={clientTransition.position.y} → server_y={serverY} (clamped={serverYClamped}) "
                f"server_x={serverX} (edge={serverReentryEdge.value}, margin={ENTRY_MARGIN_PIXELS}px)"
            )

            serverPos = Position(x=serverX, y=serverYClamped)

        elif self._clientPosition in (ClientPosition.NORTH, ClientPosition.SOUTH):
            # Vertical transition: scale X coordinate back
            scale = serverGeometry.width / clientGeometry.width
            serverX = int(clientTransition.position.x * scale)
            serverXClamped = max(0, min(serverX, serverGeometry.width - 1))

            # Server Y depends on re-entry edge
            # Position cursor INSIDE screen by ENTRY_MARGIN_PIXELS to avoid immediate re-detection
            if serverReentryEdge == Direction.TOP:
                serverY = ENTRY_MARGIN_PIXELS
            else:  # Direction.BOTTOM
                serverY = serverGeometry.height - 1 - ENTRY_MARGIN_PIXELS

            logger.info(
                f"[COORD XFORM → SERVER] Vertical: scale={scale:.4f} "
                f"client_x={clientTransition.position.x} → server_x={serverX} (clamped={serverXClamped}) "
                f"server_y={serverY} (edge={serverReentryEdge.value}, margin={ENTRY_MARGIN_PIXELS}px)"
            )

            serverPos = Position(x=serverXClamped, y=serverY)

        else:
            # Diagonal positions (future)
            raise NotImplementedError(f"Diagonal position {self._clientPosition} not yet supported")

        result = ScreenTransition(direction=serverReentryEdge, position=serverPos)
        logger.info(
            f"[COORD XFORM → SERVER] Output: server_reentry={result.direction.value} "
            f"pos=({result.position.x}, {result.position.y})"
        )
        return result
