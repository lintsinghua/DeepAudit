const express = require("express");
const { resolveAndValidateWebhookUrl } = require("../validators/url_validator");
const { dispatchWebhook } = require("../utils/http_client");

const router = express.Router();

router.post("/api/webhooks/test", async (req, res) => {
  const { callback_url, event } = req.body || {};
  try {
    const validated = await resolveAndValidateWebhookUrl(callback_url);
    const result = await dispatchWebhook(validated, { event: event || "ping" });
    return res.json(result);
  } catch (err) {
    return res.status(400).json({ error: err.message });
  }
});

module.exports = router;
