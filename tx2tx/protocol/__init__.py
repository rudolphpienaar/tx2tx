"""The wire protocol spoken between a tx2tx server and its clients.

Key components:
    - message: the message envelope, its JSON form, and builders and parsers
      that convert between messages and input events.

Typical usage:
    from tx2tx.protocol.message import Message, MessageBuilder

    line = MessageBuilder.keepaliveMessage_create().json_serialize()
    message = Message.json_deserialize(line)

Dependencies:
    tx2tx.common.types. Nothing is imported at package level, so importing
    ``tx2tx.protocol`` has no side effects.
"""

from __future__ import annotations
