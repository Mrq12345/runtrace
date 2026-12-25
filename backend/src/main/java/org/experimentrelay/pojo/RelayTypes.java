package org.experimentrelay.pojo;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;
import java.time.OffsetDateTime;
import java.util.List;

public final class RelayTypes {
    private RelayTypes() {}

    public enum Goal { RESUME, REPRODUCE }
    public enum Status { NEEDS_INFO, READY, CONFIRMED }
    public enum AttachmentKind { LOG, CONFIG }

    public record Materials(
            @NotBlank @Size(max = 120) String name,
            @Size(max = 80) String projectVersion,
            @Size(max = 160) String codeVersion,
            @NotNull Goal goal,
            @Size(max = 2000) String launchCommand,
            @Size(max = 5000) String configSummary,
            @Size(max = 12000) String logTail,
            @NotNull @Size(max = 80) List<@NotBlank @Size(max = 400) String> artifacts,
            @Size(max = 400) String selectedCheckpoint,
            boolean simulated,
            @Size(max = 36) String logAttachmentId,
            @Size(max = 36) String configAttachmentId) {

        public Materials withAttachment(AttachmentKind kind, String id, String text) {
            boolean log = kind == AttachmentKind.LOG;
            return new Materials(name, projectVersion, codeVersion, goal, launchCommand,
                    log ? configSummary : text, log ? text : logTail, artifacts, selectedCheckpoint,
                    simulated, log ? id : logAttachmentId, log ? configAttachmentId : id);
        }
    }

    public record MaterialUpdate(@Positive int expectedMaterialVersion, @NotNull @Valid Materials materials) {}
    public record Confirmation(@Positive int expectedVersion) {}
    public record ShareRequest(@NotBlank @Pattern(regexp = "[a-z][a-z0-9_-]{1,39}") String username) {}
    public record Experiment(String id, int materialVersion, OffsetDateTime createdAt, Materials materials, String owner) {}
    public record ExperimentSummary(String id, String name, int materialVersion, OffsetDateTime createdAt,
                                    Status handoverStatus, boolean handoverStale, String owner) {}
    public record ExperimentPage(List<ExperimentSummary> items, int page, int size, long total) {}

    public record AgentInput(String experimentId, int materialVersion, Materials materials) {}
    public record Evidence(String kind, String source, String locator, String excerpt) {}
    public record Entry(String text, Evidence evidence) {}
    public record MissingField(String field, String question, List<String> options) {}
    public record ModelNote(String text, String logQuote, String knowledgeSource, String knowledgeLocator) {}
    public record Draft(Status status, List<Entry> facts, List<Entry> suggestions, List<MissingField> missing,
                        ModelNote modelNote) {}
    public record Handover(String experimentId, int version, int materialVersion, Status status, boolean stale,
                           OffsetDateTime confirmedAt, Draft draft, String confirmedBy) {}
    public record HistoryEntry(int version, int materialVersion, OffsetDateTime confirmedAt, String confirmedBy) {}
    public record Snapshot(Handover handover, Materials materials) {}
    public record Attachment(String id, String fileName, AttachmentKind kind, int sizeBytes,
                             OffsetDateTime uploadedAt, String uploadedBy) {}
    public record AttachmentContent(Attachment attachment, String text) {}
}
