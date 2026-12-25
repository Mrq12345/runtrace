package org.experimentrelay.service.impl;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import org.experimentrelay.client.AgentClient;
import org.experimentrelay.exception.RelayException;
import org.experimentrelay.mapper.DiagnosisMapper;
import org.experimentrelay.pojo.DiagnosisTypes.*;
import org.experimentrelay.pojo.RelayTypes.Experiment;
import org.experimentrelay.service.DiagnosisService;
import org.experimentrelay.service.RelayService;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

@Service
public class DiagnosisServiceImpl implements DiagnosisService {
    public java.util.Map<?, ?> runtime(String actor, String experimentId, String runId, boolean terminate) {
        Run run = requireCurrent(actor, experimentId, runId);
        if (terminate && confirmation(runId).isPresent()) {
            throw RelayException.conflict("diagnosis_confirmed", "已确认排查不再终止。");
        }
        return agent.runtime(run.id(), terminate);
    }

    private record Authorized(Run run, Experiment experiment, Start startRequest) {}

    private final RelayService relay;
    private final DiagnosisMapper mapper;
    private final ObjectMapper json;
    private final AgentClient agent;
    private final TransactionTemplate tx;

    public DiagnosisServiceImpl(RelayService relay, DiagnosisMapper mapper, AgentClient agent, TransactionTemplate tx,
                                ObjectMapper json) {
        this.relay = relay;
        this.mapper = mapper;
        this.json = json;
        this.agent = agent;
        this.tx = tx;
    }

    @Override
    public Optional<Feedback> feedback(String actor, String experimentId, String runId) {
        return tx.execute(transaction -> {
            relay.experiment(actor, experimentId);
            mapper.get(experimentId, runId).orElseThrow(this::missing);
            return mapper.feedback(runId, actor);
        });
    }

    @Override
    public Feedback saveFeedback(String actor, String experimentId, String runId, Feedback input) {
        return tx.execute(transaction -> {
            relay.experiment(actor, experimentId);
            mapper.get(experimentId, runId).orElseThrow(this::missing);
            mapper.lockConfirmed(runId).orElseThrow(() -> RelayException.conflict(
                    "feedback_requires_confirmation", "请先确认本次排查，再记录复盘意见。"));
            var value = new Feedback(input.verdict(), input.remarks() == null ? "" : input.remarks().strip());
            if (mapper.lockFeedback(runId, actor).isPresent()) {
                mapper.updateFeedback(runId, actor, value);
            } else {
                mapper.insertFeedback(runId, actor, value);
            }
            return value;
        });
    }

    private Authorized prepareStart(String actor, String experimentId, Details details) {
        return tx.execute(transaction -> {
            Experiment experiment = relay.experiment(actor, experimentId);
            List<PastCase> pastCases = recentPastCases(actor);
            Run run = new Run(UUID.randomUUID().toString(), experimentId, experiment.materialVersion(),
                    OffsetDateTime.now(ZoneOffset.UTC), actor);
            mapper.insert(run);
            Start startRequest = new Start(run.materialVersion(), experimentId, experiment.materials(), details, pastCases);
            try {
                mapper.saveStart(run.id(), json.writeValueAsString(startRequest));
            } catch (JsonProcessingException error) {
                throw new IllegalStateException("Cannot save diagnosis start request", error);
            }
            return new Authorized(run, experiment, startRequest);
        });
    }

    private List<PastCase> recentPastCases(String actor) {
        List<DiagnosisMapper.ReviewedCaseRow> rows = mapper.recentReviewedCases(actor, 12);
        List<PastCase> cases = new ArrayList<>();
        for (DiagnosisMapper.ReviewedCaseRow row : rows) {
            try {
                Result saved = json.readValue(row.resultJson(), Result.class);
                List<String> codes = saved.findings() == null ? List.of()
                        : saved.findings().stream().map(Finding::code).distinct().toList();
                if (codes.isEmpty()) continue;
                String primary = saved.caseReview() == null ? null : saved.caseReview().primary();
                cases.add(new PastCase(row.runId(), row.experimentId(), codes, primary, row.verdict(), row.remarks()));
            } catch (JsonProcessingException ignored) {
                // Skip unreadable legacy entries without blocking new diagnoses.
            }
        }
        return cases;
    }

    @Override
    public View start(String actor, String experimentId, Details details) {
        Authorized authorized = prepareStart(actor, experimentId, details);
        return dispatch(actor, authorized.run, authorized.startRequest);
    }

    @Override
    public SseEmitter startStream(String actor, String experimentId, Details details) {
        Authorized authorized = prepareStart(actor, experimentId, details);
        SseEmitter emitter = new SseEmitter(60_000L);
        CompletableFuture.runAsync(() -> {
            try {
                agent.streamDiagnosis(authorized.run.id(), authorized.startRequest, (eventName, payload) -> {
                    try {
                        if ("complete".equals(eventName)) {
                            Result result = json.readValue(payload, Result.class);
                            View view = view(actor, authorized.run, result);
                            emitter.send(SseEmitter.event().name("complete")
                                    .data(json.writeValueAsString(view), MediaType.APPLICATION_JSON));
                        } else {
                            emitter.send(SseEmitter.event().name(eventName)
                                    .data(payload, MediaType.APPLICATION_JSON));
                        }
                    } catch (IOException error) {
                        throw new IllegalStateException("SSE client disconnected", error);
                    }
                });
                emitter.complete();
            } catch (Exception error) {
                try {
                    emitter.send(SseEmitter.event().name("error")
                            .data(json.writeValueAsString(java.util.Map.of(
                                    "code", error instanceof RelayException re ? re.code : "diagnosis_unavailable",
                                    "runId", authorized.run.id(),
                                    "detail", error.getMessage() == null ? "排查流式服务异常" : error.getMessage()
                            )), MediaType.APPLICATION_JSON));
                } catch (IOException ignored) {
                }
                emitter.complete();
            }
        });
        return emitter;
    }

    public View retry(String actor, String experimentId, String runId) {
        Run run = requireCurrent(actor, experimentId, runId);
        var saved = confirmation(runId);
        if (saved.isPresent()) return view(actor, run, saved.get().result(), saved.get());
        String requestJson = mapper.startRequest(runId).orElseThrow(() -> RelayException.conflict(
                "diagnosis_retry_unavailable", "旧排查没有启动快照，请基于当前材料开始新排查。"));
        try {
            return dispatch(actor, run, json.readValue(requestJson, Start.class));
        } catch (JsonProcessingException error) {
            throw new IllegalStateException("Cannot read diagnosis start request", error);
        }
    }

    private View dispatch(String actor, Run run, Start request) {
        try {
            return view(actor, run, agent.startDiagnosis(run.id(), request));
        } catch (RelayException error) {
            // The request may have reached Python. Preserve its identity for an explicit retry.
            throw new RelayException(error.status, error.code, error.getMessage(), run.id());
        }
    }

    public View latest(String actor, String experimentId) {
        Run run = tx.execute(transaction -> {
            relay.experiment(actor, experimentId);
            return mapper.latest(experimentId).orElseThrow(this::missing);
        });
        return read(actor, run);
    }

    public View get(String actor, String experimentId, String runId) {
        Run run = tx.execute(transaction -> {
            relay.experiment(actor, experimentId);
            return mapper.get(experimentId, runId).orElseThrow(this::missing);
        });
        return read(actor, run);
    }

    public RunPage list(String actor, String experimentId, int page, int size) {
        return tx.execute(transaction -> {
            Experiment experiment = relay.experiment(actor, experimentId);
            var runs = mapper.list(experimentId, experiment.materialVersion(), size + 1, (long) page * size);
            boolean hasMore = runs.size() > size;
            return new RunPage(hasMore ? runs.subList(0, size) : runs, page, size, hasMore);
        });
    }

    public View resume(String actor, String experimentId, String runId, Resume request) {
        Run run = requireCurrent(actor, experimentId, runId);
        return view(actor, run, agent.resumeDiagnosis(run.id(), request));
    }

    public View confirm(String actor, String experimentId, String runId, Confirm request) {
        Run run = requireCurrent(actor, experimentId, runId);
        var stored = confirmation(run.id());
        if (stored.isPresent()) {
            requireRevision(stored.get().result(), request.expectedRevision());
            return view(actor, run, stored.get().result(), stored.get());
        }
        Result result = agent.diagnosis(run.id());
        validate(run, result);
        requireRevision(result, request.expectedRevision());
        if (result.status() == State.NEEDS_INFO) {
            throw RelayException.conflict("diagnosis_needs_info", "请补充证据并完成排查后再确认。");
        }
        return tx.execute(transaction -> {
            Experiment experiment = relay.experiment(actor, experimentId);
            requireVersion(experiment, run);
            if (confirmation(run.id()).isEmpty()) {
                mapper.confirm(run.id(), encode(result), OffsetDateTime.now(ZoneOffset.UTC), actor);
            }
            var confirmed = confirmation(run.id()).orElseThrow();
            return new View(confirmed.result(), false, confirmed.confirmedAt(), confirmed.confirmedBy());
        });
    }

    private Run requireCurrent(String actor, String experimentId, String runId) {
        return tx.execute(transaction -> {
            Experiment experiment = relay.experiment(actor, experimentId);
            Run current = mapper.get(experimentId, runId).orElseThrow(this::missing);
            requireVersion(experiment, current);
            return current;
        });
    }

    private View read(String actor, Run run) {
        var saved = confirmation(run.id());
        return saved.isPresent() ? view(actor, run, saved.get().result(), saved.get())
                : view(actor, run, agent.diagnosis(run.id()));
    }

    private View view(String actor, Run run, Result result) {
        return view(actor, run, result, confirmation(run.id()).orElse(null));
    }

    private View view(String actor, Run run, Result result, Confirmation confirmation) {
        Experiment experiment = relay.experiment(actor, run.experimentId());
        validate(run, result);
        return new View(result, experiment.materialVersion() != run.materialVersion(),
                confirmation == null ? null : confirmation.confirmedAt(),
                confirmation == null ? null : confirmation.confirmedBy());
    }

    private void validate(Run run, Result result) {
        if (result == null || !run.id().equals(result.runId()) || result.materialVersion() != run.materialVersion()
                || result.revision() < 1 || result.status() == null || result.message() == null
                || result.findings() == null || result.suggestions() == null || result.questions() == null
                || !validReview(result) || !validMatchedCases(result)) {
            throw new RelayException(HttpStatus.BAD_GATEWAY, "invalid_diagnosis_response", "排查服务返回了无效结果。");
        }
    }

    private boolean validMatchedCases(Result result) {
        if (result.matchedCases() == null) return true;
        return result.matchedCases().stream().allMatch(c ->
                c != null && c.runId() != null && !c.runId().isBlank() && c.verdict() != null && !c.verdict().isBlank());
    }

    private boolean validReview(Result result) {
        CaseReview review = result.caseReview();
        if (review == null) return true;
        if (review.references() == null || review.primary() == null || review.note() == null || review.votes() == null
                || result.findings().stream().anyMatch(finding -> finding == null || finding.evidence() == null)) {
            return false;
        }
        var references = result.findings().stream().map(finding -> {
            var evidence = finding.evidence();
            return new ReviewReference(finding.code(), evidence.kind(), evidence.source(),
                    evidence.locator(), evidence.excerpt());
        }).toList();
        return references.equals(review.references()) && ("UNDETERMINED".equals(review.primary())
                || references.stream().anyMatch(reference -> review.primary().equals(reference.code())));
    }

    private void requireVersion(Experiment experiment, Run run) {
        if (run.materialVersion() != experiment.materialVersion()) {
            throw RelayException.conflict("diagnosis_stale", "实验材料已更新，请重新开始排查。");
        }
    }

    private void requireRevision(Result result, int expected) {
        if (result.revision() != expected) {
            throw RelayException.conflict("diagnosis_revision_conflict", "排查状态已变化，请刷新后继续。");
        }
    }

    private RelayException missing() {
        return RelayException.notFound("diagnosis_not_found", "尚未生成排查记录。");
    }

    private Optional<Confirmation> confirmation(String runId) {
        return mapper.confirmation(runId).map(row -> {
            try {
                return new Confirmation(json.readValue(row.resultJson(), Result.class), row.confirmedAt(), row.confirmedBy());
            } catch (JsonProcessingException error) {
                throw new IllegalStateException("Cannot read diagnosis confirmation", error);
            }
        });
    }

    private String encode(Result result) {
        try {
            return json.writeValueAsString(result);
        } catch (JsonProcessingException error) {
            throw new IllegalStateException("Cannot save diagnosis confirmation", error);
        }
    }
}
