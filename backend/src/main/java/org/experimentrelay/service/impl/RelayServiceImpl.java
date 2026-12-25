package org.experimentrelay.service.impl;

import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import org.experimentrelay.client.AgentClient;
import org.experimentrelay.mapper.RelayStore;
import org.experimentrelay.exception.RelayException;
import org.experimentrelay.service.RelayService;
import org.springframework.http.HttpStatus;
import org.springframework.security.provisioning.UserDetailsManager;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import static org.experimentrelay.pojo.RelayTypes.*;

@Service
public class RelayServiceImpl implements RelayService {
    private record GenerationInput(Experiment snapshot, Optional<Handover> current) {}

    private final RelayStore store;
    private final AgentClient agent;
    private final TransactionTemplate transaction;
    private final UserDetailsManager users;

    public RelayServiceImpl(RelayStore store, AgentClient agent, TransactionTemplate transaction, UserDetailsManager users) {
        this.store = store;
        this.agent = agent;
        this.transaction = transaction;
        this.users = users;
    }

    public Experiment create(String actor, Materials materials) {
        validateCheckpoint(materials);
        if (materials.logAttachmentId() != null || materials.configAttachmentId() != null) {
            throw RelayException.badRequest("invalid_attachment_reference", "请先登记实验，再上传附件。");
        }
        Experiment experiment = new Experiment(UUID.randomUUID().toString(), 1, now(), materials, actor);
        store.insert(experiment);
        return experiment;
    }

    public ExperimentPage list(String actor, int page, int size) {
        return store.list(actor, page, size);
    }

    @Transactional
    public Experiment experiment(String actor, String id) {
        return accessible(actor, id);
    }

    @Transactional
    public Experiment update(String actor, String id, MaterialUpdate update) {
        Experiment current = accessible(actor, id);
        requireEditable(current, update.expectedMaterialVersion());
        validateCheckpoint(update.materials());
        validateAttachmentReference(id, update.materials().logAttachmentId(), AttachmentKind.LOG, update.materials().logTail());
        validateAttachmentReference(id, update.materials().configAttachmentId(), AttachmentKind.CONFIG, update.materials().configSummary());
        return advance(current, update.materials());
    }

    @Transactional
    public Handover handover(String actor, String id) {
        return requireHandover(accessible(actor, id));
    }

    public Handover generate(String actor, String id) {
        GenerationInput input = transaction.execute(result -> {
            Experiment snapshot = accessible(actor, id);
            return new GenerationInput(snapshot, store.handover(snapshot).filter(handover -> !handover.stale()));
        });
        if (input.current().isPresent()) {
            return input.current().get();
        }

        Experiment snapshot = input.snapshot();
        Draft draft = agent.generate(snapshot);
        return transaction.execute(result -> {
            Experiment current = accessible(actor, id);
            requireVersion(snapshot.materialVersion(), current.materialVersion());
            Optional<Handover> previous = store.handover(current);
            if (previous.isPresent() && !previous.get().stale()) {
                return previous.get();
            }
            int version = previous.map(Handover::version).orElse(0) + 1;
            Handover handover = new Handover(id, version, current.materialVersion(), draft.status(), false, null, draft, null);
            store.saveDraft(handover);
            return handover;
        });
    }

    @Transactional
    public Handover confirm(String actor, String id, Confirmation request) {
        Experiment experiment = accessible(actor, id);
        Handover handover = requireHandover(experiment);
        if (handover.version() != request.expectedVersion() || handover.stale()) {
            throw RelayException.conflict("stale_handover", "交接单已过期，请重新读取或生成草稿。");
        }
        if (handover.status() == Status.CONFIRMED) {
            return handover;
        }
        if (handover.status() != Status.READY) {
            throw RelayException.conflict("handover_needs_info", "请补充所需材料后再确认。");
        }
        store.confirm(experiment, handover, now(), actor);
        return requireHandover(experiment);
    }

    @Transactional
    public Experiment reopen(String actor, String id, Confirmation request) {
        Experiment experiment = owned(actor, id);
        Handover current = requireHandover(experiment);
        if (current.status() != Status.CONFIRMED || current.stale() || current.version() != request.expectedVersion()) {
            throw RelayException.conflict("cannot_reopen", "只有当前已确认的版本可以开启新一轮交接。");
        }
        return advance(experiment, experiment.materials());
    }

    @Transactional
    public List<HistoryEntry> history(String actor, String id) {
        accessible(actor, id);
        return store.history(id);
    }

    @Transactional
    public Snapshot snapshot(String actor, String id, int version) {
        accessible(actor, id);
        return store.snapshot(id, version).orElseThrow(() ->
                RelayException.notFound("snapshot_not_found", "找不到已确认的交接版本。"));
    }

    @Transactional
    public List<String> shares(String actor, String id) {
        owned(actor, id);
        return store.shares(id);
    }

    @Transactional
    public List<String> share(String actor, String id, String username) {
        owned(actor, id);
        if (actor.equals(username) || !users.userExists(username)) {
            throw RelayException.badRequest("invalid_collaborator", "请选择已配置的其他成员账号。");
        }
        store.share(id, username);
        return store.shares(id);
    }

    @Transactional
    public List<String> unshare(String actor, String id, String username) {
        owned(actor, id);
        store.unshare(id, username);
        return store.shares(id);
    }

    @Transactional
    public List<Attachment> attachments(String actor, String id) {
        accessible(actor, id);
        return store.attachments(id);
    }

    @Transactional
    public AttachmentContent attachment(String actor, String id, String attachmentId) {
        accessible(actor, id);
        return requireAttachment(id, attachmentId);
    }

    @Transactional
    public Experiment upload(String actor, String id, int expected, AttachmentKind kind, String fileName, byte[] bytes) {
        Experiment experiment = accessible(actor, id);
        requireEditable(experiment, expected);
        if (fileName == null || !fileName.matches("[^\\p{Cntrl}/\\\\]{1,160}")) {
            throw RelayException.badRequest("invalid_filename", "附件名称无效。");
        }
        String text = readText(bytes);
        if (text.isBlank() || text.length() > (kind == AttachmentKind.LOG ? 12000 : 5000)) {
            throw RelayException.badRequest("invalid_attachment_size", "请上传非空文本。日志最多 12000 字符，配置最多 5000 字符。");
        }
        if (store.attachments(id).size() >= 50) {
            throw RelayException.conflict("attachment_limit", "每条实验最多保存 50 份附件。");
        }
        Attachment attachment = new Attachment(UUID.randomUUID().toString(), fileName, kind,
                text.getBytes(StandardCharsets.UTF_8).length, now(), actor);
        store.insertAttachment(id, attachment, text);
        return advance(experiment, experiment.materials().withAttachment(kind, attachment.id(), text));
    }

    private String readText(byte[] bytes) {
        try {
            String text = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes)).toString();
            if (text.startsWith("\uFEFF")) {
                text = text.substring(1);
            }
            if (text.codePoints().anyMatch(character -> Character.isISOControl(character)
                    && character != '\n' && character != '\r' && character != '\t')) {
                throw RelayException.badRequest("invalid_attachment_text", "附件仅支持 UTF-8 文本。");
            }
            return text;
        } catch (CharacterCodingException error) {
            throw RelayException.badRequest("invalid_attachment_text", "附件仅支持 UTF-8 文本。");
        }
    }

    private void validateAttachmentReference(String id, String attachmentId, AttachmentKind kind, String text) {
        if (attachmentId == null) {
            return;
        }
        AttachmentContent attachment = requireAttachment(id, attachmentId);
        if (attachment.attachment().kind() != kind || !Objects.equals(attachment.text(), text)) {
            throw RelayException.badRequest("invalid_attachment_reference", "材料与附件内容不匹配。");
        }
    }

    private Experiment accessible(String actor, String id) {
        Experiment experiment = store.lockExperiment(id).orElseThrow(() ->
                RelayException.notFound("experiment_not_found", "找不到该实验。"));
        if (!experiment.owner().equals(actor) && !store.sharedWith(id, actor)) {
            throw RelayException.notFound("experiment_not_found", "找不到该实验。");
        }
        return experiment;
    }

    private Experiment owned(String actor, String id) {
        Experiment experiment = accessible(actor, id);
        if (!experiment.owner().equals(actor)) {
            throw new RelayException(HttpStatus.FORBIDDEN, "owner_required", "只有实验拥有者可以执行该操作。");
        }
        return experiment;
    }

    private Experiment advance(Experiment experiment, Materials materials) {
        Experiment next = new Experiment(experiment.id(), experiment.materialVersion() + 1,
                experiment.createdAt(), materials, experiment.owner());
        store.replaceMaterials(next);
        return next;
    }

    private void requireEditable(Experiment experiment, int expected) {
        if (store.handover(experiment).filter(handover -> !handover.stale())
                .map(Handover::status).orElse(null) == Status.CONFIRMED) {
            throw RelayException.conflict("handover_confirmed", "交接单已确认，请先开启新一轮交接。");
        }
        requireVersion(expected, experiment.materialVersion());
    }

    private Handover requireHandover(Experiment experiment) {
        return store.handover(experiment).orElseThrow(() ->
                RelayException.notFound("handover_not_found", "尚未生成交接单。"));
    }

    private AttachmentContent requireAttachment(String id, String attachmentId) {
        return store.attachment(id, attachmentId).orElseThrow(() ->
                RelayException.notFound("attachment_not_found", "找不到该附件。"));
    }

    private void requireVersion(int expected, int actual) {
        if (expected != actual) {
            throw RelayException.conflict("material_version_conflict", "实验材料版本已变化，请读取最新材料后重试。");
        }
    }

    private void validateCheckpoint(Materials materials) {
        String selected = materials.selectedCheckpoint();
        if (selected == null || selected.isBlank()) {
            return;
        }
        String name = selected.toLowerCase(Locale.ROOT);
        boolean checkpoint = name.endsWith(".pt") || name.endsWith(".pth") || name.endsWith(".ckpt")
                || name.endsWith(".safetensors");
        if (!checkpoint || !materials.artifacts().contains(selected)) {
            throw RelayException.badRequest("invalid_checkpoint", "请选择产物清单中的 checkpoint。");
        }
    }

    private OffsetDateTime now() {
        return OffsetDateTime.now(ZoneOffset.UTC);
    }
}
