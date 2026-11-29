const express = require("express");
const { validateCallbackUrl } = require("../validators/url_validator");
const { dispatchWebhook } = require("../utils/http_client");

const router = express.Router();

router.post("/api/webhooks/test", async (req, res) => {
  const { callback_url, event } = req.body || {};
  if (!validateCallbackUrl(callback_url)) {
    return res.status(400).json({ error: "Invalid URL" });
  }
  const result = await dispatchWebhook(callback_url, { event: event || "ping" });
  return res.json(result);
});

module.exports = router;
