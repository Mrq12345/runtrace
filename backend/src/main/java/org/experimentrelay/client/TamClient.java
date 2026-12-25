package org.experimentrelay.client;

import com.fasterxml.jackson.annotation.JsonProperty;
import jakarta.annotation.PreDestroy;
import java.time.Duration;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.concurrent.*;
import org.experimentrelay.exception.RelayException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

@Component
public class TamClient {
    public record Message(String id, @JsonProperty("session_id") String runId, String content, double score) {}
    private record Data(List<Message> messages, @JsonProperty("accepted_ids") List<String> acceptedIds) {}
    private record Envelope(int code, Data data) {}
    private final RestClient http;
    private final boolean enabled;
    private final ThreadPoolExecutor readers = new ThreadPoolExecutor(4, 4, 30, TimeUnit.SECONDS,
            new ArrayBlockingQueue<>(32), Thread.ofPlatform().daemon().name("tam-search-", 0).factory());

    @PreDestroy
    void close() { readers.shutdownNow(); }

    TamClient(RestClient.Builder builder, @Value("${RELAY_TAM_URL:}") String url,
              @Value("${RELAY_TAM_TOKEN:}") String token,
              @Value("${RELAY_TAM_SERVICE_ID:runtrace}") String serviceId) {
        enabled = !url.isBlank();
        var factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofSeconds(2));
        factory.setReadTimeout(Duration.ofSeconds(5));
        builder.requestFactory(factory).defaultHeader("x-tdai-service-id", serviceId);
        if (enabled) builder.baseUrl(url.strip().replaceAll("/+$", ""));
        if (!token.isBlank()) builder.defaultHeader(HttpHeaders.AUTHORIZATION, "Bearer " + token);
        http = builder.build();
    }

    public boolean enabled() { return enabled; }

    public List<Message> read(String experimentId, String runId) {
        return messages("query", experimentId, Map.of("session_id", runId, "limit", 1));
    }

    public record Search(Map<String, List<Message>> hits, boolean partial) {}

    // Only issue read requests here. Each request keeps at most four outstanding calls,
    // and a slow gateway must not consume an unbounded number of servlet or worker threads.
    public Search search(List<String> experiments, String query) {
        if (!enabled) throw new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "tam_disabled", "尚未配置团队记忆服务。");
        var results = new HashMap<String, List<Message>>();
        var pending = new HashSet<Future<Map.Entry<String, List<Message>>>>();
        var queue = new ExecutorCompletionService<Map.Entry<String, List<Message>>>(readers);
        var ids = experiments.iterator();
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2);
        try {
            while ((ids.hasNext() || !pending.isEmpty()) && System.nanoTime() < deadline) {
                while (ids.hasNext() && pending.size() < 4) {
                    var id = ids.next();
                    pending.add(queue.submit(() -> Map.entry(id,
                            messages("search", id, Map.of("query", query, "limit", 11)))));
                }
                var done = queue.poll(deadline - System.nanoTime(), TimeUnit.NANOSECONDS);
                if (done == null) break;
                pending.remove(done);
                try {
                    var part = done.get();
                    results.put(part.getKey(), part.getValue());
                } catch (ExecutionException error) {
                    if (!(error.getCause() instanceof RelayException)) throw unavailable();
                }
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw unavailable();
        } catch (RejectedExecutionException overloaded) {
            // Return completed scopes only, explicitly marked as incomplete below.
        } finally {
            pending.forEach(task -> task.cancel(true));
        }
        if (results.isEmpty() && !experiments.isEmpty()) throw unavailable();
        return new Search(results, results.size() < experiments.size());
    }

    public String add(String experimentId, String runId, String text) {
        Data data = call("add", experimentId, Map.of("session_id", runId,
                "messages", List.of(Map.of("role", "user", "content", text))));
        if (data.acceptedIds() == null || data.acceptedIds().size() != 1 ||
                data.acceptedIds().getFirst() == null || data.acceptedIds().getFirst().isBlank()) throw unavailable();
        return data.acceptedIds().getFirst();
    }

    private List<Message> messages(String operation, String experimentId, Map<String, Object> fields) {
        var messages = call(operation, experimentId, fields).messages();
        if (messages == null || messages.stream().anyMatch(m -> m == null || m.id() == null || m.id().isBlank()
                || m.content() == null || !Double.isFinite(m.score())))
            throw unavailable();
        return messages;
    }

    private Data call(String operation, String experimentId, Map<String, Object> fields) {
        if (!enabled) throw new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "tam_disabled", "尚未配置团队记忆服务。");
        var body = new HashMap<String, Object>(fields);
        body.put("team_id", experimentId);
        body.put("user_id", "runtrace");
        body.put("agent_id", "case-library");
        try {
            var response = http.post().uri("/v3/conversation/" + operation).body(body).retrieve().body(Envelope.class);
            if (response == null || response.code() != 0 || response.data() == null) throw unavailable();
            return response.data();
        } catch (RestClientException error) {
            throw unavailable();
        }
    }

    private RelayException unavailable() {
        return new RelayException(HttpStatus.SERVICE_UNAVAILABLE, "tam_unavailable", "团队记忆服务暂时不可用，请重试。");
    }
}
