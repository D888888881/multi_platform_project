-- MySQL 8.0: binlog retention 3 days
--   mysql -u root -p < script/ops/mysql_binlog_retain_3days.sql
-- Also merge script/ops/my.cnf.binlog_3days.snippet into my.ini [mysqld]

SHOW VARIABLES LIKE 'log_bin';
SHOW VARIABLES LIKE 'binlog_expire_logs_seconds';

SET GLOBAL binlog_expire_logs_seconds = 259200;

SHOW VARIABLES LIKE 'binlog_expire_logs_seconds';

PURGE BINARY LOGS BEFORE NOW() - INTERVAL 3 DAY;

SHOW BINARY LOGS;
