"""Backward-compat wrapper. Use app.services.ignition_engine instead."""

from app.services.ignition_engine import IgnitionEngine, ignition_engine

OtpService = IgnitionEngine
otp_service = ignition_engine
