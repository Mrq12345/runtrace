package org.experimentrelay.mapper;

import java.time.OffsetDateTime;

public final class RelayRows {
    private RelayRows() {}

    public record ExperimentRow(String id, int materialVersion, OffsetDateTime createdAt,
                                String materialJson, String ownerName) {}

    public record ExperimentSummaryRow(String id, String name, int materialVersion, OffsetDateTime createdAt,
                                       String status, Integer handoverMaterialVersion, String ownerName) {}

    public record HandoverRow(int version, int materialVersion, String status, OffsetDateTime confirmedAt,
                              String draftJson, String confirmedBy) {}

    public record HistoryRow(int version, int materialVersion, OffsetDateTime confirmedAt, String confirmedBy) {}

    public record SnapshotRow(int version, int materialVersion, OffsetDateTime confirmedAt, String draftJson,
                              String confirmedBy, String materialJson) {}

    public record AttachmentRow(String id, String fileName, String kind, int sizeBytes, OffsetDateTime uploadedAt,
                                String uploadedBy) {}

    public record AttachmentContentRow(String id, String fileName, String kind, int sizeBytes,
                                       OffsetDateTime uploadedAt, String uploadedBy, String textContent) {}
}
