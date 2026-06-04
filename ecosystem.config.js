const path = require('path');
const projectRoot = path.resolve(__dirname);

module.exports = {
  apps: [
    {
      name: 'spatial-auth',
      script: path.join(projectRoot, 'backend', 'start.sh'),
      interpreter: '/bin/bash',
      cwd: path.join(projectRoot, 'backend'),
      watch: false,
      error_file: path.join(projectRoot, 'backend', 'logs', 'err.log'),
      out_file: path.join(projectRoot, 'backend', 'logs', 'out.log'),
      log_file: path.join(projectRoot, 'backend', 'logs', 'combined.log'),
      time: true,
      env: {
        ENVIRONMENT: 'development',
        PORT: 8000
      },
      env_production: {
        ENVIRONMENT: 'staging',
        PORT: 8000
      }
    }
  ]
};
