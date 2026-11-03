// pm2 definition for the EC2 box. Kept in the repo so a deploy can never leave the server
// running a stale hand-written copy of it.
//
// ONE worker, on purpose: the proactive loops, schedulers and the heartbeat run inside the
// process. A second worker would do every piece of background work twice.
const path = require("path");

module.exports = {
  apps: [
    {
      name: "orgos-backend",
      cwd: path.resolve(__dirname, ".."),
      script: "venv/bin/uvicorn",
      args: "app.main:app --host 127.0.0.1 --port 8000",
      interpreter: "none",
      // The box has ~1 GB: restart before the kernel kills it.
      max_memory_restart: "800M",
      autorestart: true,
    },
  ],
};
