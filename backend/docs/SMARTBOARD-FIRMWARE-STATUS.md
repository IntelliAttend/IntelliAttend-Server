# SmartBoard Firmware — Live Status Report

## Current Situation

Physical board **IASB-4208** (Device ID: `24b7fc146fc07bb7`) is hitting our server right now. Here is every request from the last 15 minutes:

| Time | Endpoint | Result | User | Device |
|------|----------|--------|------|--------|
| 11:26:03 | POST /heartbeat | **401** | anonymous | 24b7fc146fc07bb7 |
| 11:26:03 | GET /time | **200** | anonymous | 24b7fc146fc07bb7 |
| 11:26:04 | GET /preflight | **401** | anonymous | 24b7fc146fc07bb7 |
| 11:26:34 | GET /preflight | **401** | anonymous | 24b7fc146fc07bb7 |
| 11:27:36 | GET /preflight | **401** | anonymous | 24b7fc146fc07bb7 |
| 11:28:36 | GET /preflight | **401** | anonymous | 24b7fc146fc07bb7 |
| 11:29:36 | GET /preflight | **401** | anonymous | 24b7fc146fc07bb7 |

**Summary:** 30+ requests in total. Only `/board/time` returns 200 (it does not require auth). Every auth-protected endpoint returns **401**.

## What This Means

The board is **still sending an expired Firebase ID Token** in the `Authorization: Bearer` header. The server correctly rejects it.

The `TokenManager` code you confirmed as complete has **not been deployed** to the physical board. The physical board (IASB-4208 in Hall 4208) is still running old firmware.

## What Needs to Happen

1. **Build** the firmware with `TokenManager`, 401 replay interceptor, and heartbeat force-refresh included
2. **Deploy** the build to IASB-4208 (and eventually all boards)
3. **Verify** — the server logs will change from:
   ```
   User: anonymous | Device: 24b7fc146fc07bb7 → 401
   ```
   to:
   ```
   User: board_4211_b@mrcet.ac.in | Device: 24b7fc146fc07bb7 → 200
   ```

## Server Side

The server is running the updated code and accepting requests. No server changes needed.

## Contact

If the `TokenManager` code is not yet complete or if you are blocked on anything, please reply with details. Otherwise, please confirm:
- When the TokenManager build will be deployed to IASB-4208
- Who will verify the board is getting 200 responses
