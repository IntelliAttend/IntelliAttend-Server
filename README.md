# 🔐 Attendance Server API

> **The central backend system** powering the Smart Attendance ecosystem. RESTful API built with Node.js, deployed on Google Cloud Run with auto-scaling.

[![Cloud Run](https://img.shields.io/badge/Google%20Cloud-Run-4285F4?logo=google-cloud)](https://cloud.google.com/run)
[![Node.js](https://img.shields.io/badge/Node.js-18.x-339933?logo=node.js)](https://nodejs.org/)
[![Firebase](https://img.shields.io/badge/Firebase-Admin%20SDK-FFCA28?logo=firebase)](https://firebase.google.com/)
[![Docker](https://img.shields.io/badge/Docker-Containerized-2496ED?logo=docker)](https://www.docker.com/)

---

## 🎯 What This API Does

This is the **brain** of the entire attendance system. Every action — from scanning a QR code to generating reports — flows through this API.

**Core Responsibilities:**
- 🔑 **Authentication:** JWT-based user login (students, teachers, admins)
- 📊 **Attendance Recording:** Validate QR codes and mark students present
- 🎫 **QR Code Generation:** Create unique time-limited codes for each class session
- 📱 **Real-time Updates:** Push attendance data to Firebase for live dashboards
- 📧 **Notifications:** Send alerts to parents/admins via email/SMS
- 📈 **Reports:** Generate attendance analytics and export to PDF/CSV

---

## 🏗️ Tech Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| **Runtime** | Node.js 18 | JavaScript execution environment |
| **Framework** | Express.js | Web server and routing |
| **Database** | Firebase Realtime Database | Real-time data synchronization |
| **Authentication** | JWT (jsonwebtoken) | Secure token-based auth |
| **Hosting** | Google Cloud Run | Serverless container deployment |
| **Container** | Docker | Consistent deployment environment |
| **CI/CD** | GitHub Actions | Automated testing and deployment |

---

## 📁 Project Structure

```
attendance-server-api/
├── src/
│   ├── controllers/        # Request handlers
│   │   ├── auth.controller.js
│   │   ├── attendance.controller.js
│   │   ├── qr.controller.js
│   │   └── reports.controller.js
│   ├── middleware/         # Express middleware
│   │   ├── auth.middleware.js
│   │   └── errorHandler.js
│   ├── routes/            # API endpoints
│   │   ├── auth.routes.js
│   │   ├── attendance.routes.js
│   │   ├── qr.routes.js
│   │   └── reports.routes.js
│   ├── services/          # Business logic
│   │   ├── firebase.service.js
│   │   ├── qr.service.js
│   │   └── notification.service.js
│   ├── utils/             # Helper functions
│   │   ├── qrGenerator.js
│   │   └── validators.js
│   └── app.js            # Express app setup
├── tests/                # Unit and integration tests
├── .github/
│   └── workflows/
│       └── deploy.yml    # CI/CD pipeline
├── Dockerfile            # Container configuration
├── package.json
├── .env.example          # Environment variables template
└── README.md
```

---

## 🚀 Quick Start

### **Prerequisites**
- Node.js 18.x or higher
- Firebase project with Realtime Database enabled
- Google Cloud account (for deployment)

### **1. Clone the Repository**
```bash
git clone git@github.com:YOUR-ORG/attendance-server-api.git
cd attendance-server-api
```

### **2. Install Dependencies**
```bash
npm install
```

### **3. Configure Environment Variables**
```bash
cp .env.example .env
```

Edit `.env` with your credentials:
```env
PORT=8080
NODE_ENV=development

# Firebase
FIREBASE_PROJECT_ID=your-project-id
FIREBASE_DATABASE_URL=https://your-project.firebaseio.com

# JWT
JWT_SECRET=your-super-secret-key-change-this
JWT_EXPIRES_IN=24h

# QR Code Settings
QR_CODE_EXPIRY_MINUTES=5
```

### **4. Add Firebase Service Account**
1. Download your Firebase service account JSON from Firebase Console
2. Save it as `serviceAccountKey.json` (DO NOT commit this file!)
3. Or set `FIREBASE_SERVICE_ACCOUNT` environment variable with the JSON content

### **5. Run the Server**
```bash
# Development mode (with hot reload)
npm run dev

# Production mode
npm start
```

The API will be running at `http://localhost:8080`

---

## 📡 API Endpoints

### **Authentication**
```http
POST /api/auth/login
POST /api/auth/register
POST /api/auth/refresh-token
```

### **QR Code Management**
```http
POST /api/qr/generate       # Generate QR code for a class session
GET  /api/qr/validate/:code # Validate a scanned QR code
```

### **Attendance**
```http
POST /api/attendance/mark           # Mark student present
GET  /api/attendance/class/:classId # Get attendance for a class
GET  /api/attendance/student/:studentId # Get student's attendance history
```

### **Reports**
```http
GET  /api/reports/daily/:date
GET  /api/reports/weekly/:classId
GET  /api/reports/monthly/:classId
POST /api/reports/export/csv
POST /api/reports/export/pdf
```

**Full API documentation:** See [API_DOCS.md](./docs/API_DOCS.md)

---

## 🐳 Docker Deployment

### **Build the Image**
```bash
docker build -t attendance-api .
```

### **Run Locally**
```bash
docker run -p 8080:8080 \
  -e FIREBASE_PROJECT_ID=your-project \
  -e JWT_SECRET=your-secret \
  attendance-api
```

### **Deploy to Google Cloud Run**
```bash
# Build and push to Google Container Registry
gcloud builds submit --tag gcr.io/YOUR-PROJECT/attendance-api

# Deploy to Cloud Run
gcloud run deploy attendance-api \
  --image gcr.io/YOUR-PROJECT/attendance-api \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated
```

---

## 🔒 Security Best Practices

✅ **Never commit credentials** - Use environment variables  
✅ **Use Organization Secrets** - For GitHub Actions deployment  
✅ **Enable CORS** - Only allow trusted frontend domains  
✅ **Rate limiting** - Prevent API abuse  
✅ **Input validation** - Sanitize all user inputs  
✅ **HTTPS only** - Cloud Run enforces this automatically  

---

## 🧪 Testing

```bash
# Run all tests
npm test

# Run tests with coverage
npm run test:coverage

# Run specific test suite
npm test -- auth.test.js
```

---

## 📊 Monitoring & Logs

**View Cloud Run Logs:**
```bash
gcloud logging read "resource.type=cloud_run_revision" --limit 50
```

**Monitor Performance:**
- Access the Cloud Run dashboard in Google Cloud Console
- Set up uptime checks and alerts

---

## 🤝 Contributing

See the [Organization Contributing Guidelines](https://github.com/YOUR-ORG/.github/blob/main/CONTRIBUTING.md)

---

## 📜 License

MIT License - See [LICENSE](LICENSE) file

---

**🔗 Related Repositories:**
- [Smartboard Web App](https://github.com/YOUR-ORG/attendance-smartboard-web)
- [Mobile App](https://github.com/YOUR-ORG/attendance-mobile-app)
- [Admin Panel](https://github.com/YOUR-ORG/attendance-admin-panel)