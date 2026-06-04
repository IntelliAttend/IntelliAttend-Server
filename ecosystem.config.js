module.exports = {
  apps: [
    {
      name: 'intelliattend-backend',
      script: './start.sh',
      interpreter: '/bin/bash',
      cwd: './backend',
      watch: false,
      env: {
        ENVIRONMENT: 'development',
        PORT: 8000
      },
      env_production: {
        ENVIRONMENT: 'production',
        PORT: 8000
      }
    }
  ]
};
