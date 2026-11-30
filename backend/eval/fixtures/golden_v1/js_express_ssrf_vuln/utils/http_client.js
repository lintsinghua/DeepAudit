async function dispatchWebhook(targetUrl, payload) {
  const response = await fetch(targetUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    redirect: "follow",
  });
  const text = await response.text();
  return {
    status: response.status,
    preview: text.slice(0, 500),
  };
}

module.exports = { dispatchWebhook };
