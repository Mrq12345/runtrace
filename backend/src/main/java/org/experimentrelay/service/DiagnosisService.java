package org.experimentrelay.service;

import static org.experimentrelay.pojo.DiagnosisTypes.*;

import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

public interface DiagnosisService {
    java.util.Optional<Feedback> feedback(String actor, String experimentId, String runId);
    Feedback saveFeedback(String actor, String experimentId, String runId, Feedback feedback);
    java.util.Map<?, ?> runtime(String actor, String experimentId, String runId, boolean terminate);
    View start(String actor, String experimentId, Details details);
    SseEmitter startStream(String actor, String experimentId, Details details);
    View retry(String actor, String experimentId, String runId);
    View latest(String actor, String experimentId);
    View get(String actor, String experimentId, String runId);
    RunPage list(String actor, String experimentId, int page, int size);
    View resume(String actor, String experimentId, String runId, Resume request);
    View confirm(String actor, String experimentId, String runId, Confirm request);
}
