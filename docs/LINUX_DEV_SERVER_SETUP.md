# 🐧 Linux Development Server Setup Guide

This guide explains how to turn your Ubuntu Linux PC into a central development server for testing the **IntelliAttend** ecosystem (Mobile, SmartBoard, and Faculty apps).

---

## 1. Prerequisites (What your Linux PC needs)
*   **OS**: Ubuntu 22.04 LTS or 24.04 LTS (Recommended).
*   **Network**: Connected to the **same WiFi/Router** as your Mobile and SmartBoard devices.
*   **Access**: Sudo privileges (your user password).

---

## 2. Initial PC Setup
Open the terminal on your Ubuntu PC and run these commands to install the required tools:

```bash
# Update the system
sudo apt update && sudo apt upgrade -y

# Install Python, Venv, and Git
sudo apt install -y python3-pip python3-venv git
```

---

## 3. Clone the Repository
On your Ubuntu PC, navigate to where you want the project (e.g., your Home folder) and clone the code:

```bash
git clone https://github.com/IntelliAttend/IntelliAttend-Server.git
cd IntelliAttend-Server
```

---

## 4. Manual Transfer of Secrets 🔒
**Stop!** Because we added `.env` and `intelliattend-*.json` to `.gitignore`, they are not on GitHub. You must manually move them from your Mac to your Linux PC.

### Method A: Using a USB Drive
1.  On your Mac, copy `.env` (from the `backend/` folder) and your `serviceAccountKey.json` to a USB drive.
2.  Plug the USB into the Linux PC.
3.  Copy them into the `IntelliAttend-Server/backend/` folder on the Linux PC.

### Method B: Using Secure Copy (Terminal)
If both PCs are on the same WiFi, run this from your **Mac terminal**:
```bash
# Replace 'user' and 'ip' with your Ubuntu username and IP
# scp backend/.env user@ubuntu-ip:~/IntelliAttend-Server/backend/
# scp backend/your-service-key.json user@ubuntu-ip:~/IntelliAttend-Server/backend/
```

---

## 5. Backend Environment Setup
On the Linux PC terminal:

```bash
cd backend

# Create virtual environment
python3 -m venv venv

# Activate it
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

---

## 6. Networking & Firewall 🌐
For your Mobile and SmartBoard to talk to this server, you must allow traffic through the Ubuntu firewall.

```bash
# Allow port 8000
sudo ufw allow 8000/tcp

# Find your Ubuntu Local IP Address
hostname -I
```
*Take note of the IP address (usually looks like `192.168.x.x`).*

---

## 7. Start the Server
Run the server tied to your local IP address so other devices can reach it:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

---

## 8. Connecting your Devices
In your Mobile App or SmartBoard configuration:
*   **Old**: `http://localhost:8000`
*   **New**: `http://<YOUR_UBUNTU_IP>:8000` (e.g., `http://192.168.1.15:8000`)

---

## 🚀 Pro Tip: Run in Background
To keep the server running even if you close the terminal, use **Screen**:
1. Run `screen -S backend`.
2. Run the `uvicorn` command.
3. Press `Ctrl+A` then `D` to detach.
4. To go back, run `screen -r backend`.

---

## 9. Secure Public Access (Optional but Recommended) 🌐
To use a domain like `api.intelliattend.balaseetharamanjaneyulu.com` instead of a local IP, use a **Cloudflare Tunnel**. This eliminates the need for port forwarding.

1.  **Install Cloudflared**:
    ```bash
    curl -L --output cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
    sudo dpkg -i cloudflared.deb
    ```
2.  **Authenticate**:
    ```bash
    cloudflared tunnel login
    ```
3.  **Create & Run Tunnel**:
    ```bash
    cloudflared tunnel create intelliattend
    # Route your domain (e.g., api.intelliattend.balaseetharamanjaneyulu.com) 
    # in your Cloudflare Dashboard to point to localhost:8000
    cloudflared tunnel run intelliattend
    ```
4.  **Update Config**: Ensure `backend/.env` has `BASE_URL=https://api.intelliattend.balaseetharamanjaneyulu.com`.
