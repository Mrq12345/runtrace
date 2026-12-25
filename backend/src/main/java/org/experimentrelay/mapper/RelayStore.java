package org.experimentrelay.mapper;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import org.springframework.stereotype.Repository;

import static org.experimentrelay.pojo.RelayTypes.*;

@Repository
public class RelayStore {
    private final RelayMapper mapper;
    private final ObjectMapper json;

    public RelayStore(RelayMapper mapper, ObjectMapper json) {
        this.mapper = mapper;
        this.json = json;
    }

    public void insert(Experiment experiment) {
        mapper.insertExperiment(experiment.id(), experiment.materials().name(), encode(experiment.materials()),
                experiment.materialVersion(), experiment.createdAt(), experiment.owner());
    }

    public Optional<Experiment> lockExperiment(String id) {
        return Optional.ofNullable(mapper.lockExperiment(id)).map(row -> new Experiment(row.id(), row.materialVersion(),
                row.createdAt(), decode(row.materialJson(), Materials.class), row.ownerName()));
    }

    public ExperimentPage list(String actor, int page, int size) {
        List<ExperimentSummary> rows = mapper.listExperiments(actor, size, (long) page * size).stream()
                .map(row -> new ExperimentSummary(row.id(), row.name(), row.materialVersion(), row.createdAt(),
                        readStatus(row.status()),
                        row.handoverMaterialVersion() != null && row.handoverMaterialVersion() != row.materialVersion(),
                        row.ownerName()))
                .toList();
        return new ExperimentPage(rows, page, size, mapper.countExperiments(actor));
    }

    public boolean sharedWith(String id, String actor) {
        return mapper.sharedWith(id, actor);
    }

    public List<String> shares(String id) {
        return mapper.shares(id);
    }

    public void share(String id, String user) {
        if (!sharedWith(id, user)) {
            mapper.insertShare(id, user);
        }
    }

    public void unshare(String id, String user) {
        mapper.deleteShare(id, user);
    }

    public void replaceMaterials(Experiment experiment) {
        mapper.replaceMaterials(experiment.id(), experiment.materials().name(), encode(experiment.materials()),
                experiment.materialVersion());
    }

    public Optional<Handover> handover(Experiment experiment) {
        return Optional.ofNullable(mapper.handover(experiment.id())).map(row -> new Handover(experiment.id(),
                row.version(), row.materialVersion(), readStatus(row.status()),
                row.materialVersion() != experiment.materialVersion(), row.confirmedAt(),
                decode(row.draftJson(), Draft.class), row.confirmedBy()));
    }

    public void saveDraft(Handover handover) {
        String draft = encode(handover.draft());
        int updated = mapper.updateDraft(handover.experimentId(), handover.version(), handover.materialVersion(),
                handover.status().name(), draft);
        if (updated == 0) {
            mapper.insertDraft(handover.experimentId(), handover.version(), handover.materialVersion(),
                    handover.status().name(), draft);
        }
    }

    public void confirm(Experiment experiment, Handover handover, OffsetDateTime time, String actor) {
        mapper.confirm(experiment.id(), time, actor);
        mapper.insertSnapshot(experiment.id(), handover.version(), experiment.materialVersion(),
                encode(experiment.materials()), encode(handover.draft()), time, actor);
    }

    public List<HistoryEntry> history(String id) {
        return mapper.history(id).stream()
                .map(row -> new HistoryEntry(row.version(), row.materialVersion(), row.confirmedAt(), row.confirmedBy()))
                .toList();
    }

    public Optional<Snapshot> snapshot(String id, int version) {
        return Optional.ofNullable(mapper.snapshot(id, version)).map(row ->
                new Snapshot(new Handover(id, row.version(), row.materialVersion(), Status.CONFIRMED, false,
                        row.confirmedAt(), decode(row.draftJson(), Draft.class), row.confirmedBy()),
                        decode(row.materialJson(), Materials.class)));
    }

    public void insertAttachment(String experimentId, Attachment attachment, String text) {
        mapper.insertAttachment(attachment.id(), experimentId, attachment.fileName(), attachment.kind().name(), text,
                attachment.sizeBytes(), attachment.uploadedAt(), attachment.uploadedBy());
    }

    public List<Attachment> attachments(String experimentId) {
        return mapper.attachments(experimentId).stream().map(row -> new Attachment(row.id(), row.fileName(),
                AttachmentKind.valueOf(row.kind()), row.sizeBytes(), row.uploadedAt(), row.uploadedBy())).toList();
    }

    public Optional<AttachmentContent> attachment(String experimentId, String attachmentId) {
        return Optional.ofNullable(mapper.attachment(experimentId, attachmentId)).map(row ->
                new AttachmentContent(new Attachment(row.id(), row.fileName(), AttachmentKind.valueOf(row.kind()),
                        row.sizeBytes(), row.uploadedAt(), row.uploadedBy()), row.textContent()));
    }

    private Status readStatus(String value) {
        return value == null ? null : Status.valueOf(value);
    }

    private String encode(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (JsonProcessingException error) {
            throw new IllegalStateException("Cannot encode relay record", error);
        }
    }

    private <T> T decode(String value, Class<T> type) {
        try {
            return json.readValue(value, type);
        } catch (JsonProcessingException error) {
            throw new IllegalStateException("Cannot decode relay record", error);
        }
    }
}
