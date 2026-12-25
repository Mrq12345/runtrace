# MySQL 持久层

Java 按 Controller、Service、MyBatis Mapper 分层。同一套业务 API 支持原有 H2 和 MySQL 8.4。MySQL 使用 InnoDB、utf8mb4 和 UTC 会话时间。共享列表按拥有者和共享成员分别查询，再合并可见记录。确认事务锁定对应实验行，并在同一事务里写入历史快照。

使用空 MySQL 数据库并为应用账号配置 SELECT、INSERT、UPDATE、DELETE、CREATE、INDEX 和 REFERENCES 权限。启动前提供以下变量，密码从本地安全配置传入。

```powershell
$env:RELAY_DB_URL = 'jdbc:mysql://127.0.0.1:3307/experiment_relay?sslMode=REQUIRED&connectionTimeZone=UTC&forceConnectionTimeZoneToSession=true'
$env:RELAY_DB_USER = 'relay_app'
$env:RELAY_DB_SCHEMA = 'schema-mysql.sql'
```

旧 H2 数据迁移使用 scripts/MigrateDatabase.java。先停止旧应用并备份 .mv.db。把 H2 和 MySQL JDBC 驱动同时放到 Java classpath，再传入 H2 路径（不带 .mv.db）和 schema-mysql.sql。工具只接受空目标表，校验表行数，失败回滚数据复制。

数据库验收使用与业务数据隔离的 relay_acceptance 数据库，将 RELAY_DB_URL 指向它后运行 scripts/verify_mysql.py。它会复测并发确认、权限、共享、历史与重启。
