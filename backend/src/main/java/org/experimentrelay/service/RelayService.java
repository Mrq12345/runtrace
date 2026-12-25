package org.experimentrelay.service;

import java.util.List;

import static org.experimentrelay.pojo.RelayTypes.*;

public interface RelayService {
    Experiment create(String actor, Materials materials);
    ExperimentPage list(String actor, int page, int size);
    Experiment experiment(String actor, String id);
    Experiment update(String actor, String id, MaterialUpdate update);
    Handover handover(String actor, String id);
    Handover generate(String actor, String id);
    Handover confirm(String actor, String id, Confirmation request);
    Experiment reopen(String actor, String id, Confirmation request);
    List<HistoryEntry> history(String actor, String id);
    Snapshot snapshot(String actor, String id, int version);
    List<String> shares(String actor, String id);
    List<String> share(String actor, String id, String username);
    List<String> unshare(String actor, String id, String username);
    List<Attachment> attachments(String actor, String id);
    AttachmentContent attachment(String actor, String id, String attachmentId);
    Experiment upload(String actor, String id, int expected, AttachmentKind kind, String fileName, byte[] bytes);
}
