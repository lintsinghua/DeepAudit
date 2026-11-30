<?php
require_once __DIR__ . '/../Helpers/SessionStore.php';

class ProfileController {
    private SessionStore $store;

    public function __construct() {
        $this->store = new SessionStore();
    }

    public function loadProfile(string $rawCookie) {
        if ($rawCookie === '') {
            return null;
        }
        return $this->store->restoreProfileCookie($rawCookie);
    }

    public function loadPreferences(string $rawJson): array {
        return $this->store->decodeJsonPrefs($rawJson);
    }
}
