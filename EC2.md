# EC2 deploy (PM2)

Repo: https://github.com/GhoshC01/claude_metadata.git

PM2 should already be installed on the server.

## First time

```bash
cd ~
git clone https://github.com/GhoshC01/claude_metadata.git
cd claude_metadata
bash deploy/ec2-setup.sh
```

Then set keys:

```bash
nano .env
# ANTHROPIC_API_KEY=sk-ant-...
# API_KEY=your-secret   (optional)

pm2 restart claude-pdf-metadata
```

Open:

- UI: `http://YOUR_EC2_IP:5007/`
- Health: `http://YOUR_EC2_IP:5007/api/health`

Allow inbound **TCP 5007** in the EC2 security group (or put Nginx on 80/443).

## Update code later

```bash
cd ~/claude_metadata
bash deploy/ec2-update.sh
```

## Useful PM2 commands

```bash
pm2 status
pm2 logs claude-pdf-metadata
pm2 restart claude-pdf-metadata
pm2 stop claude-pdf-metadata
```
