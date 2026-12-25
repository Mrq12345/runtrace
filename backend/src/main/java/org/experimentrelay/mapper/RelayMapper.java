package org.experimentrelay.mapper;

import java.time.OffsetDateTime;
import java.util.List;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import static org.experimentrelay.mapper.RelayRows.*;

@Mapper
public interface RelayMapper {
    void insertExperiment(@Param("id") String id, @Param("name") String name,
                          @Param("materialJson") String materialJson, @Param("materialVersion") int materialVersion,
                          @Param("createdAt") OffsetDateTime createdAt, @Param("ownerName") String ownerName);

    ExperimentRow lockExperiment(@Param("id") String id);

    List<ExperimentSummaryRow> listExperiments(@Param("actor") String actor, @Param("size") int size,
                                               @Param("offset") long offset);

    long countExperiments(@Param("actor") String actor);

    boolean sharedWith(@Param("id") String id, @Param("memberName") String memberName);

    List<String> shares(@Param("id") String id);

    void insertShare(@Param("id") String id, @Param("memberName") String memberName);

    void deleteShare(@Param("id") String id, @Param("memberName") String memberName);

    void replaceMaterials(@Param("id") String id, @Param("name") String name,
                          @Param("materialJson") String materialJson, @Param("materialVersion") int materialVersion);

    HandoverRow handover(@Param("id") String id);

    int updateDraft(@Param("id") String id, @Param("version") int version,
                    @Param("materialVersion") int materialVersion, @Param("status") String status,
                    @Param("draftJson") String draftJson);

    void insertDraft(@Param("id") String id, @Param("version") int version,
                     @Param("materialVersion") int materialVersion, @Param("status") String status,
                     @Param("draftJson") String draftJson);

    void confirm(@Param("id") String id, @Param("confirmedAt") OffsetDateTime confirmedAt,
                 @Param("confirmedBy") String confirmedBy);

    void insertSnapshot(@Param("id") String id, @Param("version") int version,
                        @Param("materialVersion") int materialVersion, @Param("materialJson") String materialJson,
                        @Param("draftJson") String draftJson, @Param("confirmedAt") OffsetDateTime confirmedAt,
                        @Param("confirmedBy") String confirmedBy);

    List<HistoryRow> history(@Param("id") String id);

    SnapshotRow snapshot(@Param("id") String id, @Param("version") int version);

    void insertAttachment(@Param("id") String id, @Param("experimentId") String experimentId,
                          @Param("fileName") String fileName, @Param("kind") String kind,
                          @Param("textContent") String textContent, @Param("sizeBytes") int sizeBytes,
                          @Param("uploadedAt") OffsetDateTime uploadedAt, @Param("uploadedBy") String uploadedBy);

    List<AttachmentRow> attachments(@Param("experimentId") String experimentId);

    AttachmentContentRow attachment(@Param("experimentId") String experimentId,
                                    @Param("attachmentId") String attachmentId);
}
