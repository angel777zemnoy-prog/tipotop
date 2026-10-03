<?php
/* Run from the command line: php php/migrate.php */
if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    header('Content-Type: text/plain; charset=utf-8');
    exit("Forbidden\n");
}

require __DIR__ . '/bootstrap.php';

try {
    $db = database();
    $db->exec(
        "CREATE TABLE IF NOT EXISTS users (
            uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_general_ci PRIMARY KEY,
            login VARCHAR(10) CHARACTER SET ascii COLLATE ascii_general_ci NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)
        )"
    );
    $db->exec(
        "CREATE TABLE IF NOT EXISTS login_rate_limits (
            attempt_key CHAR(64) PRIMARY KEY,
            attempts SMALLINT UNSIGNED NOT NULL,
            window_started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        )"
    );
    $db->exec(
        "CREATE TABLE IF NOT EXISTS user_progress (
            user_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_general_ci PRIMARY KEY,
            progress_json JSON NOT NULL,
            revision BIGINT UNSIGNED NOT NULL DEFAULT 0,
            generation BIGINT UNSIGNED NOT NULL DEFAULT 0,
            updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
            CONSTRAINT user_progress_user_fk FOREIGN KEY (user_uuid) REFERENCES users (uuid) ON DELETE CASCADE
        )"
    );
    $tableCheck = $db->prepare(
        'SELECT table_name FROM information_schema.tables
         WHERE table_schema = DATABASE() AND table_name = :table_name LIMIT 1'
    );
    foreach (array('users', 'login_rate_limits', 'user_progress') as $table) {
        $tableCheck->execute(array(':table_name' => $table));
        if ($tableCheck->fetchColumn() === false) {
            throw new RuntimeException('Required table is missing after migration: ' . $table);
        }
    }
    echo "Database migration completed.\n";
} catch (Throwable $error) {
    fwrite(STDERR, "Migration failed: " . $error->getMessage() . "\n");
    exit(1);
}
