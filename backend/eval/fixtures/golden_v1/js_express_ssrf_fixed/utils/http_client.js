const https = require("https");

async function dispatchWebhook(validatedTarget, payload) {
  const urlObj = new URL(validatedTarget.url);
  const body = JSON.stringify(payload);
  return new Promise((resolve, reject) => {
    const req = https.request(
      {
        host: validatedTarget.pinnedIp,
        port: 443,
        path: urlObj.pathname + urlObj.search,
        method: "POST",
        servername: validatedTarget.hostname,
        headers: {
          Host: validatedTarget.hostname,
          "Content-Type": "application/json",
          "Content-Length": Buffer.byteLength(body),
        },
        timeout: 5000,
      },
      (res) => {
        if (res.statusCode && res.statusCode >= 300 && res.statusCode < 400) {
          req.destroy();
          return reject(new Error("Redirects are disallowed"));
        }
        resolve({ status: res.statusCode || 200 });
      }
    );
    req.on("error", reject);
    req.write(body);
    req.end();
  });
}

module.exports = { dispatchWebhook };
