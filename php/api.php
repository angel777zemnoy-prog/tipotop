<?php
require __DIR__ . '/bootstrap.php';

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    json_response(405, array('error' => 'Разрешены только POST-запросы.'));
}

$action = isset($_GET['action']) ? $_GET['action'] : '';
$payload = request_payload();

try {
    $db = database();

    if ($action === 'register') {
        $login = normalized_login(isset($payload['login']) ? $payload['login'] : null);
        $password = isset($payload['password']) ? $payload['password'] : null;
        if ($login === null) {
            json_response(422, array('error' => 'Логин: 6–10 латинских букв или цифр.'));
        }
        if (!valid_password($password)) {
            json_response(422, array('error' => 'Пароль должен содержать ровно 6 цифр.'));
        }
        if (login_exists($db, $login)) {
            json_response(409, array(
                'error' => 'Этот логин уже занят.',
                'suggested_login' => suggested_login($db, $login),
            ));
        }

        $uuid = uuid_v4();
        $statement = $db->prepare(
            'INSERT INTO users (uuid, login, password_hash, status) VALUES (:uuid, :login, :password_hash, :status)'
        );
        try {
            $statement->execute(array(
                ':uuid' => $uuid,
                ':login' => $login,
                ':password_hash' => password_hash($password, PASSWORD_DEFAULT),
                ':status' => 'active',
            ));
        } catch (PDOException $error) {
            if (is_duplicate_key_error($error)) {
                json_response(409, array(
                    'error' => 'Этот логин уже занят.',
                    'suggested_login' => suggested_login($db, $login),
                ));
            }
            throw $error;
        }

        start_secure_session();
        session_regenerate_id(true);
        $_SESSION['user_uuid'] = $uuid;
        $_SESSION['user_login'] = $login;
        json_response(201, array('uuid' => $uuid, 'login' => $login, 'status' => 'active'));
    }

    if ($action === 'me') {
        start_secure_session();
        if (!isset($_SESSION['user_uuid']) || !isset($_SESSION['user_login'])) {
            json_response(401, array('error' => 'Авторизация требуется.'));
        }

        $statement = $db->prepare('SELECT uuid, login, status FROM users WHERE uuid = :uuid LIMIT 1');
        $statement->execute(array(':uuid' => $_SESSION['user_uuid']));
        $user = $statement->fetch();
        if (!$user || $user['status'] !== 'active') {
            json_response(401, array('error' => 'Авторизация требуется.'));
        }

        json_response(200, array('uuid' => $user['uuid'], 'login' => $user['login'], 'status' => $user['status']));
    }

    if ($action === 'login') {
        $login = normalized_login(isset($payload['login']) ? $payload['login'] : null);
        $password = isset($payload['password']) ? $payload['password'] : null;
        if ($login === null || !valid_password($password)) {
            json_response(401, array('error' => 'Неверный логин или пароль.'));
        }
        if (login_is_rate_limited($db, $login)) {
            header('Retry-After: 900');
            json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
        }
        $statement = $db->prepare(
            'SELECT uuid, login, password_hash, status FROM users WHERE login = :login LIMIT 1'
        );
        $statement->execute(array(':login' => $login));
        $user = $statement->fetch();
        if (!$user || !password_verify($password, $user['password_hash'])) {
            $attempts = record_failed_login($db, $login);
            if ($attempts > 5) {
                header('Retry-After: 900');
                json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
            }
            json_response(401, array('error' => 'Неверный логин или пароль.'));
        }
        if ($user['status'] !== 'active') {
            json_response(403, array('error' => 'Учётная запись сейчас недоступна.'));
        }

        clear_failed_logins($db, $login);
        start_secure_session();
        session_regenerate_id(true);
        $_SESSION['user_uuid'] = $user['uuid'];
        $_SESSION['user_login'] = $user['login'];
        json_response(200, array('uuid' => $user['uuid'], 'login' => $user['login'], 'status' => $user['status']));
    }

    json_response(404, array('error' => 'Неизвестное действие API.'));
} catch (Throwable $error) {
    error_log('Tipotop API error: ' . $error->getMessage());
    json_response(500, array('error' => 'Внутренняя ошибка сервера.'));
}
