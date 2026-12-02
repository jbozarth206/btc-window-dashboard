// pm2 (works on Windows, macOS, Linux).  Needs Node only for pm2 itself; the app is Python.
//   npm i -g pm2
//   pm2 start deploy/ecosystem.config.js
//   pm2 save && pm2 startup        # follow the printed command so it survives reboots
//   pm2 logs btc-window
module.exports = {
  apps: [{
    name: "btc-window",
    script: "run.py",
    interpreter: process.platform === "win32" ? "python" : "python3",
    cwd: __dirname + "/..",
    autorestart: true,
    restart_delay: 5000,
    env: { HOST: "0.0.0.0", PORT: "8787", PYTHONUNBUFFERED: "1" },
  }],
};
