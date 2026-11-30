<?php

class SessionStore {
    public function restoreProfileCookie(string $cookieValue) {
        $decoded = base64_decode($cookieValue, true);
        if ($decoded === false) {
            return null;
        }
        return unserialize($decoded);
    }

    public function decodeJsonPrefs(string $json): array {
        $data = json_decode($json, true);
        return is_array($data) ? $data : [];
    }
}
