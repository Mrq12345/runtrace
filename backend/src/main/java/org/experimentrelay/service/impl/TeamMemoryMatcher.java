package org.experimentrelay.service.impl;

import java.util.*;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.experimentrelay.pojo.DiagnosisTypes.Finding;

/** Only fixed dictionary labels may cross the TAM boundary in diagnosis-based queries. */
final class TeamMemoryMatcher {
    private TeamMemoryMatcher() {}

    private static final Map<String, String> ISSUES = Map.of(
            "GPU_OOM", "显存 GPU OOM",
            "FILE_NOT_FOUND", "文件 路径 目录",
            "NAN_LOSS", "NaN 梯度溢出 loss",
            "NCCL_TIMEOUT", "NCCL 通信超时",
            "CUDA_ASSERT", "CUDA 断言 非法访存",
            "MISSING_ARTIFACT", "产物缺失 输出文件");
    private record Term(String label, Pattern pattern) {
        Term(String label, String pattern) { this(label, Pattern.compile(pattern, Pattern.CASE_INSENSITIVE)); }
        boolean matches(String text) { return pattern.matcher(text).find(); }
    }

    private static final List<Term> PHASES = List.of(
            new Term("恢复", "恢复|断点|续训|续跑|\\b(?:resume|restore)\\b"),
            new Term("验证", "验证(?!通过|成功|结果)|评估|\\b(?:val|eval|validation|evaluation)\\b"),
            new Term("启动", "启动|初始化|\\b(?:startup|initialization)\\b"),
            new Term("训练", "训练|反传|\\b(?:train|training|backward)\\b"));
    private static final List<Term> ERROR_NAMES = List.of(
            new Term("GPU_OOM", "\\boom\\b|gpu_oom|out ?of ?memory|显存(不足|溢出)"),
            new Term("FILE_NOT_FOUND", "filenotfound|file_not_found|文件(不存在|找不到)|no such file"),
            new Term("NAN_LOSS", "\\bnan\\b|nan_loss|梯度溢出"),
            new Term("NCCL_TIMEOUT", "nccl|通信超时"),
            new Term("CUDA_ASSERT", "cuda_assert|设备端断言|device-side assert"),
            new Term("MISSING_ARTIFACT", "missing_artifact|产物缺失"));
    private static final List<Term> TOPICS = List.of(
            new Term("批量", "批量|批大小|样本数|batch[ _-]?size|microbatch|梯度累积"),
            new Term("序列长度", "序列|长度|截断|长.{0,3}(句|文本|输入)|句长|seq[ _-]?len|sequence|padding|tokeniz|max_tokens"),
            new Term("梯度记录", "梯度记录|反向图|计算图|autograd|no_grad|requires_grad|inference_mode"),
            new Term("预测张量", "预测|指标|算分|输出张量|logits|predictions?|metrics?"),
            new Term("数据清单", "(数据|样本|训练集|测试集)(清单|索引|列表|标注)|manifest|数据集|dataset|annotations?\\.json"),
            new Term("配置文件", "配置|工作目录|起始目录|config|\\.ya?ml\\b|\\bcwd\\b"),
            new Term("检查点", "检查点|权重|模型文件|checkpoint|\\.ckpt\\b|\\.pth\\b"),
            new Term("挂载", "挂载|共享存储|数据卷|mount|\\bnfs\\b"),
            new Term("混合精度", "混合精度|\\b(?:amp|fp16|bf16)\\b|gradscaler"),
            new Term("学习率", "学习率|learning.rate|\\blr\\b"),
            new Term("集合通信", "集合通信|all[ _-]?(?:reduce|gather)|broadcast"),
            new Term("索引越界", "越界|out of bounds|indexselect|invalid index"),
            new Term("磁盘配额", "配额|磁盘空间|disk quota|no space left"));
    private static final Pattern WORD = Pattern.compile("[a-z0-9_]{2,}|[\\p{IsHan}]{2,}");
    private static final Set<String> GENERIC = Set.of("出现", "问题", "导致", "不足", "无法", "失败", "错误",
            "如何", "怎么", "排查", "异常", "检查", "没有", "需要", "时候", "发生", "复盘", "训练");

    private static Set<String> topics(String text) {
        return TOPICS.stream().filter(t -> t.matches(text)).map(Term::label)
                .collect(Collectors.toCollection(LinkedHashSet::new));
    }

    private static String phase(String text) {
        return PHASES.stream().filter(t -> t.matches(text)).map(Term::label).findFirst().orElse("");
    }

    private static Set<String> words(String text) {
        var result = new HashSet<String>();
        var matcher = WORD.matcher(text.toLowerCase(Locale.ROOT));
        while (matcher.find()) {
            var token = matcher.group();
            if (token.charAt(0) < 128) result.add(token);
            else for (int i = 1; i < token.length(); i++) result.add(token.substring(i - 1, i + 1));
        }
        result.removeAll(GENERIC);
        return result;
    }

    record Signal(String code, String phase, Set<String> topics) {}
    record Rank(int weight, String reason) {}
    record Query(List<Signal> signals, String text, Set<String> words, Set<String> topics,
                 Set<String> errorNames, String manualPhase) {
        boolean automatic() { return !signals.isEmpty(); }
        boolean checkCodes() { return automatic() || !errorNames.isEmpty(); }
        boolean generic() { return automatic() && signals.stream().allMatch(s -> s.phase.isEmpty() && s.topics.isEmpty()); }

        Optional<Rank> rank(String summary, Set<String> sourceCodes) {
            var shared = TeamMemoryMatcher.topics(summary);
            shared.retainAll(topics);
            String stage = phase(summary);
            if (!automatic()) {
                if (checkCodes() && Collections.disjoint(errorNames, sourceCodes)) return Optional.empty();
                if (!manualPhase.isEmpty() && !stage.isEmpty() && !stage.equals(manualPhase)) return Optional.empty();
                boolean sameStage = !stage.isEmpty() && stage.equals(manualPhase);
                var overlap = TeamMemoryMatcher.words(summary);
                overlap.retainAll(words);
                if (shared.isEmpty() && (!topics.isEmpty() || (!checkCodes() && overlap.isEmpty() && !sameStage)) &&
                        !summary.toLowerCase(Locale.ROOT).contains(text.toLowerCase(Locale.ROOT))) return Optional.empty();
                return Optional.of(new Rank(4 * shared.size() + overlap.size() + (sameStage ? 2 : 0), ""));
            }
            Rank best = null;
            for (var signal : signals) {
                if (!sourceCodes.contains(signal.code)) continue;
                if (!signal.phase.isEmpty() && !stage.isEmpty() && !stage.equals(signal.phase)) continue;
                var common = new LinkedHashSet<>(signal.topics);
                common.retainAll(shared);
                boolean sameStage = !stage.isEmpty() && stage.equals(signal.phase);
                if (!signal.topics.isEmpty() && common.isEmpty()) continue;
                if (!signal.phase.isEmpty() && !sameStage && common.isEmpty()) continue;
                int weight = common.size() * 4 + (sameStage ? 2 : 0);
                String reason = signal.code + (sameStage ? " · " + stage : "")
                        + (common.isEmpty() ? "" : " · " + String.join("、", common));
                if (best == null || weight > best.weight) best = new Rank(weight, reason);
            }
            return Optional.ofNullable(best);
        }
    }

    static Query manual(String q) {
        var codes = ERROR_NAMES.stream().filter(t -> t.matches(q)).map(Term::label)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        var expansion = codes.stream().map(ISSUES::get).collect(Collectors.joining(" "));
        var stage = phase(q);
        var tags = topics(q);
        var search = String.join(" ", q.strip(), expansion, stage, String.join(" ", tags)).strip();
        return new Query(List.of(), search, words(q), tags, codes, stage);
    }

    static Optional<Query> from(List<Finding> findings, String context) {
        var signals = new ArrayList<Signal>();
        var terms = new LinkedHashSet<String>();
        var extra = topics(context);
        var tags = new LinkedHashSet<>(extra);
        for (var f : findings) {
            if (!ISSUES.containsKey(f.code()) || f.evidence() == null) continue;
            var line = Objects.toString(f.evidence().excerpt(), "");
            String stage = phase(context);
            if (stage.isEmpty()) stage = phase(Objects.toString(f.phase(), ""));
            if (stage.isEmpty()) stage = phase(line);
            var local = topics(line);
            local.addAll(extra);
            tags.addAll(local);
            signals.add(new Signal(f.code(), stage, local));
            terms.add(ISSUES.get(f.code()));
            if (!stage.isEmpty()) terms.add(stage);
            terms.addAll(local);
        }
        // Unknown notes should not silently turn into a generic result.
        if (signals.isEmpty() || (!context.isBlank() && phase(context).isEmpty() && extra.isEmpty()))
            return Optional.empty();
        return Optional.of(new Query(signals, String.join(" ", terms), Set.of(), tags, Set.of(), ""));
    }
}
