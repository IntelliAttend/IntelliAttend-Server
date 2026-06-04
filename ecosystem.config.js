module.exports = {
  apps: [
    {
      name: 'spatial-auth',
      script: './start.sh',
      interpreter: '/bin/bash',
      cwd: './backend',
      watch: false,
      error_file: './logs/err.log',
      out_file: './logs/out.log',
      log_file: './logs/combined.log',
      time: true,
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
