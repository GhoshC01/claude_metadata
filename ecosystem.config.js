module.exports = {
  apps: [
    {
      name: "claude-pdf-metadata",
      script: ".venv/bin/uvicorn",
      // 0.0.0.0 so EC2 public IP / security group can reach the app.
      // Put Nginx in front for production domains (see deploy/nginx.example.conf).
      args: "main:app --host 0.0.0.0 --port 5005 --workers 1",
      cwd: __dirname,
      interpreter: "none",
      autorestart: true,
      max_restarts: 20,
      min_uptime: "5s",
      kill_timeout: 10000,
      env: {
        NODE_ENV: "production",
      },
    },
  ],
};
