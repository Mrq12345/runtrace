package org.experimentrelay.client;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.function.BiConsumer;
import java.util.function.Function;
import org.experimentrelay.exception.RelayException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;
import org.experimentrelay.pojo.DiagnosisTypes.*;

import static org.experimentrelay.pojo.RelayTypes.*;

@Component
public class AgentClient {
    private static final Logger LOG = LoggerFactory.getLogger(AgentClient.class);
    private static final String REQUEST_ID = "X-Request-Id";
    private final RestClient client;
    private final HttpClient streamClient;
    private final ObjectMapper json;
    private final String baseUrl;
    private final Duration timeout;

    AgentClient(RestClient.Builder builder, ObjectMapper json, @Value("${relay.agent-url}") String url,
                @Value("${relay.agent-timeout}") Duration timeout) {
        this.baseUrl = url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
        this.timeout = timeout;
        this.json = json;
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(timeout);
        factory.setReadTimeout(timeout);
        client = builder.baseUrl(this.baseUrl).requestFactory(factory).build();
        streamClient = HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(timeout)
                .build();
    }

    public Draft generate(Experiment experiment) {
        Draft draft;
        try {
            draft = client.post().uri("/internal/handover/draft")
                    .body(new AgentInput(experiment.id(), experiment.materialVersion(), experiment.materials()))
                    .retrieve().body(Draft.class);
        } catch (RestClientException error) {
            throw new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "agent_unavailable", "生成服务暂时不可用，请稍后重试。");
        }
        if (!valid(draft)) {
            throw new RelayException(HttpStatus.BAD_GATEWAY, "invalid_agent_response", "生成服务返回了无效草稿。");
        }
        return draft;
    }

    public Result startDiagnosis(String id, Start request) {
        return diagnosisCall(id, "start", requestId -> client.post().uri("/internal/diagnosis/{id}", id)
                .header(REQUEST_ID, requestId).body(request).retrieve().body(Result.class));
    }

    public void streamDiagnosis(String id, Start request, BiConsumer<String, String> onEvent) {
        long start = System.nanoTime();
        String requestId = UUID.randomUUID().toString();
        String outcome = "failed";
        try {
            HttpRequest httpRequest = HttpRequest.newBuilder()
                    .uri(URI.create(baseUrl + "/internal/diagnosis/" + id + "/stream"))
                    .timeout(timeout)
                    .header("Content-Type", "application/json")
                    .header("Accept", "text/event-stream")
                    .header(REQUEST_ID, requestId)
                    .POST(HttpRequest.BodyPublishers.ofString(json.writeValueAsString(request), StandardCharsets.UTF_8))
                    .build();
            HttpResponse<InputStream> response = streamClient.send(httpRequest, HttpResponse.BodyHandlers.ofInputStream());
            if (response.statusCode() != 200) {
                outcome = "http_" + response.statusCode();
                throw new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "diagnosis_unavailable", "排查流式服务暂时不可用。");
            }
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(response.body(), StandardCharsets.UTF_8))) {
                String eventName = "message";
                StringBuilder data = new StringBuilder();
                String line;
                while ((line = reader.readLine()) != null) {
                    if (line.startsWith("event:")) {
                        eventName = line.substring(6).trim();
                    } else if (line.startsWith("data:")) {
                        if (!data.isEmpty()) data.append('\n');
                        data.append(line.substring(5).trim());
                    } else if (line.isEmpty() && !data.isEmpty()) {
                        onEvent.accept(eventName, data.toString());
                        if ("complete".equals(eventName)) outcome = "STREAM_COMPLETED";
                        eventName = "message";
                        data.setLength(0);
                    }
                }
                if (!data.isEmpty()) {
                    onEvent.accept(eventName, data.toString());
                    if ("complete".equals(eventName)) outcome = "STREAM_COMPLETED";
                }
            }
        } catch (RelayException error) {
            throw error;
        } catch (Exception error) {
            outcome = "transport_error";
            throw new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "diagnosis_unavailable", "排查服务暂时不可用，请稍后重试。");
        } finally {
            LOG.info("diagnosis_call request_id={} run_id={} operation=stream outcome={} duration_ms={}",
                    requestId, id, outcome, TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start));
        }
    }

    public Result diagnosis(String id) {
        return diagnosisCall(id, "read", requestId -> client.get().uri("/internal/diagnosis/{id}", id)
                .header(REQUEST_ID, requestId).retrieve().body(Result.class));
    }

    public Result resumeDiagnosis(String id, Resume request) {
        return diagnosisCall(id, "resume", requestId -> client.post().uri("/internal/diagnosis/{id}/resume", id)
                .header(REQUEST_ID, requestId).body(request).retrieve().body(Result.class));
    }

    public java.util.Map<?, ?> runtime(String id, boolean terminate) {
        try {
            return terminate ? client.post().uri("/internal/diagnosis/{id}/terminate", id).retrieve().body(java.util.Map.class)
                    : client.get().uri("/internal/diagnosis/{id}/runtime", id).retrieve().body(java.util.Map.class);
        } catch (RestClientException error) {
            throw new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "diagnosis_unavailable", "执行服务暂不可用。");
        }
    }

    private Result diagnosisCall(String runId, String operation, Function<String, Result> call) {
        long start = System.nanoTime();
        String requestId = UUID.randomUUID().toString();
        String outcome = "failed";
        try {
            Result result = call.apply(requestId);
            outcome = result == null || result.status() == null ? "invalid_response" : result.status().name();
            return result;
        } catch (RestClientResponseException error) {
            outcome = "http_" + error.getStatusCode().value();
            throw switch (error.getStatusCode().value()) {
                case 400 -> RelayException.badRequest("diagnosis_evidence_required", "请先补充至少一项证据。");
                case 404 -> RelayException.notFound("diagnosis_not_found", "排查记录尚不可读，请重新开始。");
                case 409 -> RelayException.conflict("diagnosis_revision_conflict", "排查状态已变化，请刷新后继续。");
                default -> new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "diagnosis_unavailable", "排查服务暂时不可用，请稍后重试。");
            };
        } catch (RestClientException error) {
            outcome = "transport_error";
            throw new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "diagnosis_unavailable", "排查服务暂时不可用，请稍后重试。");
        } finally {
            LOG.info("diagnosis_call request_id={} run_id={} operation={} outcome={} duration_ms={}",
                    requestId, runId, operation, outcome, TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start));
        }
    }

    private boolean valid(Draft draft) {
        return draft != null && draft.status() != null && draft.status() != Status.CONFIRMED
                && draft.missing() != null
                && ((draft.status() == Status.READY) == draft.missing().isEmpty())
                && draft.missing().stream().allMatch(field -> field != null
                    && present(field.field()) && present(field.question()) && field.options() != null
                    && field.options().stream().allMatch(this::present))
                && validEntries(draft.facts(), "experiment") && validEntries(draft.suggestions(), "knowledge");
    }

    private boolean validEntries(List<Entry> entries, String kind) {
        return entries != null && entries.stream().allMatch(entry -> entry != null && present(entry.text())
                && entry.evidence() != null && kind.equals(entry.evidence().kind())
                && present(entry.evidence().source()) && present(entry.evidence().locator())
                && present(entry.evidence().excerpt()));
    }

    private boolean present(String value) {
        return value != null && !value.isBlank();
    }
}
