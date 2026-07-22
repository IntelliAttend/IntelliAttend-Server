import asyncio
import logging
import socket

from app.core.config import settings

logger = logging.getLogger(__name__)


async def scan_bytes(data: bytes) -> tuple[bool, str]:
    if not settings.CLAMAV_ENABLED:
        return True, "CLAMAV_DISABLED"

    host = settings.CLAMAV_HOST
    port = settings.CLAMAV_PORT

    try:
        loop = asyncio.get_running_loop()

        def _sync_scan():
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(settings.CLAMAV_TIMEOUT_SECONDS)
            try:
                sock.connect((host, port))
                sock.sendall(b"zINSTREAM\0")

                chunk_size = 64 * 1024
                offset = 0
                while offset < len(data):
                    chunk = data[offset : offset + chunk_size]
                    size = len(chunk).to_bytes(4, byteorder="big")
                    sock.sendall(size + chunk)
                    offset += chunk_size

                sock.sendall((0).to_bytes(4, byteorder="big"))
                response = sock.recv(4096).decode("utf-8", errors="replace").strip()
                return response
            except socket.timeout:
                return "ERROR: ClamAV connection timed out"
            except ConnectionRefusedError:
                return "ERROR: ClamAV connection refused"
            except Exception as e:
                return f"ERROR: {e}"
            finally:
                sock.close()

        response = await loop.run_in_executor(None, _sync_scan)

        if response.startswith("stream:"):
            result = response.replace("stream:", "").strip()
            if result.startswith("OK"):
                return True, "CLEAN"
            elif "FOUND" in result:
                virus_name = result.replace("FOUND", "").strip()
                logger.warning("ClamAV detected malware: %s", virus_name)
                return False, f"MALWARE_DETECTED:{virus_name}"
            else:
                logger.warning("ClamAV unexpected response: %s", response)
                return True, f"UNKNOWN:{response}"

        if response.startswith("ERROR"):
            logger.warning("ClamAV error: %s", response)
            return True, f"SCAN_ERROR:{response}"

        logger.warning("ClamAV unparseable response: %s", response)
        return True, f"UNPARSEABLE:{response}"

    except ImportError:
        return True, "CLAMAV_DISABLED"
