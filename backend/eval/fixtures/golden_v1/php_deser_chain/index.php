<?php
require_once __DIR__ . '/Controllers/ProfileController.php';

$controller = new ProfileController();
$action = $_GET['action'] ?? 'profile';

if ($action === 'prefs') {
    $prefs = $controller->loadPreferences($_COOKIE['ui_prefs'] ?? '{}');
    echo json_encode($prefs);
} else {
    $profile = $controller->loadProfile($_COOKIE['user_profile'] ?? '');
    echo json_encode(['user' => $profile]);
}
