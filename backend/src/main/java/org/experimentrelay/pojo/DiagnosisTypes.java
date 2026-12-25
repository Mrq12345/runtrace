package org.experimentrelay.pojo;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;
import java.time.OffsetDateTime;
import java.util.List;
import org.experimentrelay.pojo.RelayTypes.Evidence;
import org.experimentrelay.pojo.RelayTypes.Materials;
import org.experimentrelay.pojo.RelayTypes.ModelNote;

public final class DiagnosisTypes {
    private DiagnosisTypes() {}

    public enum State { NEEDS_INFO, ISSUE_FOUND, NO_KNOWN_ISSUE }

    public record Details(
            @Size(max = 12000) String logTail, @Size(max = 5000) String configSummary, Integer exitCode,
            @Size(max = 80) List<@NotBlank @Size(max = 400) String> expectedArtifacts,
            @Size(max = 80) List<@NotBlank @Size(max = 400) String> observedArtifacts) {}

    public record Resume(@Positive int expectedRevision, @NotNull @Valid Details details) {}
    public record Confirm(@Positive int expectedRevision) {}
    public enum Verdict { USEFUL, WRONG_PRIORITY, INSUFFICIENT_EVIDENCE }
    public record Feedback(@NotNull Verdict verdict, @Size(max = 400) String remarks) {}

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PastCase(String runId, String experimentId, List<String> codes, String primary,
                           String verdict, String remarks) {
        public PastCase {
            codes = codes == null ? List.of() : codes;
            remarks = remarks == null ? "" : remarks;
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record Start(int materialVersion, String experimentId, Materials materials, Details details,
                        List<PastCase> pastCases) {
        public Start {
            pastCases = pastCases == null ? List.of() : pastCases;
        }
        public Start(int materialVersion, String experimentId, Materials materials, Details details) {
            this(materialVersion, experimentId, materials, details, List.of());
        }
    }

    public record Run(String id, String experimentId, int materialVersion, OffsetDateTime createdAt, String createdBy) {}
    public record RunSummary(String runId, int materialVersion, OffsetDateTime createdAt, String createdBy,
                             boolean stale, OffsetDateTime confirmedAt, String confirmedBy) {}
    public record RunPage(List<RunSummary> items, int page, int size, boolean hasMore) {}
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    public record Finding(String code, String text, Evidence evidence, String phase) {}
    public record Question(String field, String question) {}
    public record Stage(String name, String outcome, double durationMs) {}
    public record Trace(String requestId, String operation, String requestedRetrieval, String effectiveRetrieval,
                        int candidateCount, int citationCount, List<String> evidenceSources, List<Stage> stages) {}

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record Result(String runId, int materialVersion, int revision, State status, String message,
                         List<Finding> findings, List<Finding> suggestions, List<Question> questions,
                         String retrievalMode, ModelNote modelNote, Trace trace,
                         CaseReview caseReview, List<PastCase> matchedCases) {
        public Result {
            matchedCases = matchedCases == null ? List.of() : matchedCases;
        }
    }

    public record ReviewReference(String code, String kind, String source, String locator, String excerpt) {}
    public record RoleVote(String role, String primary, java.util.Map<String, Integer> tokens) {}

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CaseReview(String mode, String primary, String reason, String note,
                             List<ReviewReference> references, List<RoleVote> votes,
                             List<String> toolsUsed, Integer repairs) {}

    public record Confirmation(Result result, OffsetDateTime confirmedAt, String confirmedBy) {}
    public record View(Result result, boolean stale, OffsetDateTime confirmedAt, String confirmedBy) {}
}
