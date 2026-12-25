import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.OffsetDateTime;
import java.util.Calendar;
import java.util.List;
import java.util.TimeZone;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

/** Copy a stopped H2 store into an empty MySQL schema. */
class MigrateDatabase {
    private static final List<String> TABLES = List.of("experiment_run", "handover_sheet",
            "handover_history", "experiment_share", "experiment_attachment", "diagnosis_run", "diagnosis_confirmation",
            "diagnosis_team_memory");

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            throw new IllegalArgumentException("Pass the H2 database path without .mv.db and schema-mysql.sql");
        }
        String sourcePath = Path.of(args[0]).toAbsolutePath().toString().replace('\\', '/');
        String targetUrl = System.getenv("RELAY_DB_URL");
        if (targetUrl == null || !targetUrl.startsWith("jdbc:mysql:")) {
            throw new IllegalArgumentException("Set RELAY_DB_URL to an empty MySQL schema");
        }
        try (var source = DriverManager.getConnection("jdbc:h2:file:" + sourcePath + ";IFEXISTS=TRUE;ACCESS_MODE_DATA=r", "sa", "");
             var target = DriverManager.getConnection(targetUrl, System.getenv("RELAY_DB_USER"), System.getenv("RELAY_DB_PASSWORD"))) {
            try (var schema = target.createStatement()) {
                for (String statement : Files.readString(Path.of(args[1])).split(";")) {
                    if (!statement.isBlank()) schema.execute(statement);
                }
            }
            target.setAutoCommit(false);
            try {
                for (String table : TABLES) {
                    if (count(target, table) != 0) {
                        throw new IllegalStateException("Target table is not empty: " + table);
                    }
                }
                for (String table : TABLES) {
                    int copied = sourceHasTable(source, table) ? copy(source, target, table) : 0;
                    if (count(target, table) != copied) {
                        throw new IllegalStateException("Row count mismatch in " + table);
                    }
                    System.out.println(table + " " + copied);
                }
                target.commit();
            } catch (Exception error) {
                target.rollback();
                throw error;
            }
        }
    }

    private static boolean sourceHasTable(Connection database, String table) throws Exception {
        try (var tables = database.getMetaData().getTables(null, "PUBLIC", table.toUpperCase(java.util.Locale.ROOT), null)) {
            return tables.next();
        }
    }

    private static int count(Connection database, String table) throws Exception {
        try (var query = database.createStatement(); var result = query.executeQuery("SELECT COUNT(*) FROM " + table)) {
            result.next();
            return result.getInt(1);
        }
    }

    private static int copy(Connection source, Connection target, String table) throws Exception {
        Calendar utc = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
        try (var query = source.createStatement(); var rows = query.executeQuery("SELECT * FROM " + table)) {
            var columns = rows.getMetaData();
            int size = columns.getColumnCount();
            String names = IntStream.rangeClosed(1, size).mapToObj(index -> columnName(rows, index))
                    .collect(Collectors.joining(", "));
            String placeholders = String.join(", ", java.util.Collections.nCopies(size, "?"));
            try (var insert = target.prepareStatement("INSERT INTO " + table + " (" + names + ") VALUES (" + placeholders + ")")) {
                int total = 0;
                while (rows.next()) {
                    for (int index = 1; index <= size; index++) {
                        switch (columns.getColumnType(index)) {
                            case Types.TIMESTAMP_WITH_TIMEZONE -> {
                                var value = rows.getObject(index, OffsetDateTime.class);
                                insert.setTimestamp(index, value == null ? null : Timestamp.from(value.toInstant()), utc);
                            }
                            case Types.CLOB -> insert.setString(index, rows.getString(index));
                            default -> insert.setObject(index, rows.getObject(index));
                        }
                    }
                    insert.executeUpdate();
                    total++;
                }
                return total;
            }
        }
    }

    private static String columnName(ResultSet rows, int index) {
        try {
            return "`" + rows.getMetaData().getColumnName(index).toLowerCase(java.util.Locale.ROOT) + "`";
        } catch (java.sql.SQLException error) {
            throw new IllegalStateException(error);
        }
    }
}
