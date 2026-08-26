"""Backward-compat wrapper. Use app.services.realtime_gateway instead."""

from app.services.realtime_gateway import RealtimeGateway, realtime_gateway

RealtimeService = RealtimeGateway
realtime = realtime_gateway
