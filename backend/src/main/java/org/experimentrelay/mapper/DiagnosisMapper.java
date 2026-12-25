package org.experimentrelay.mapper;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.experimentrelay.pojo.DiagnosisTypes.Run;
import org.experimentrelay.pojo.DiagnosisTypes.RunSummary;
import org.experimentrelay.pojo.DiagnosisTypes.Feedback;

@Mapper
public interface DiagnosisMapper {
    record ConfirmationRow(String resultJson, OffsetDateTime confirmedAt, String confirmedBy) {}
    record ReviewedCaseRow(String runId, String experimentId, String resultJson, String verdict, String remarks) {}
    record MemorySource(String experimentId, String runId, String name, int materialVersion,
                        String owner, String confirmedBy, OffsetDateTime confirmedAt) {}

    record Publication(String runId, String tamMessageId, String summary) {}
    record MemoryHit(String experimentId, String runId, String tamMessageId, String summary,
                     String name, int materialVersion, String owner, String confirmedBy,
                     OffsetDateTime confirmedAt, String resultJson) {
        public MemorySource source() {
            return new MemorySource(experimentId, runId, name, materialVersion, owner, confirmedBy, confirmedAt);
        }
    }
    List<String> visiblePublishedExperiments(@Param("actor") String actor, @Param("limit") int limit);
    List<MemoryHit> visibleHits(@Param("actor") String actor, @Param("ids") List<String> ids,
                               @Param("includeResult") boolean includeResult);
    Optional<Publication> publication(@Param("runId") String runId);
    Optional<Publication> lockPublication(@Param("runId") String runId);
    void recordPublication(Publication publication);
    Optional<MemorySource> visibleMemorySource(@Param("actor") String actor,
            @Param("experimentId") String experimentId, @Param("runId") String runId);

    void insert(@Param("run") Run run);
    void saveStart(@Param("id") String id, @Param("requestJson") String requestJson);
    Optional<String> startRequest(@Param("id") String id);
    Optional<Run> latest(@Param("experimentId") String experimentId);
    Optional<Run> get(@Param("experimentId") String experimentId, @Param("id") String id);
    List<RunSummary> list(@Param("experimentId") String experimentId, @Param("currentVersion") int currentVersion,
                          @Param("limit") int limit, @Param("offset") long offset);
    List<ReviewedCaseRow> recentReviewedCases(@Param("actor") String actor, @Param("limit") int limit);
    Optional<ConfirmationRow> confirmation(@Param("id") String id);
    Optional<String> lockConfirmed(@Param("id") String id);
    Optional<Feedback> feedback(@Param("id") String id, @Param("actor") String actor);
    Optional<Feedback> lockFeedback(@Param("id") String id, @Param("actor") String actor);
    void insertFeedback(@Param("id") String id, @Param("actor") String actor, @Param("value") Feedback value);
    void updateFeedback(@Param("id") String id, @Param("actor") String actor, @Param("value") Feedback value);
    void confirm(@Param("id") String id, @Param("resultJson") String resultJson,
                 @Param("time") OffsetDateTime time, @Param("actor") String actor);
}
