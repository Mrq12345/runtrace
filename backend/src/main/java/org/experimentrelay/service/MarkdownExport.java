package org.experimentrelay.service;

import org.experimentrelay.pojo.RelayTypes.Entry;
import org.experimentrelay.pojo.RelayTypes.Snapshot;

public final class MarkdownExport {
    private MarkdownExport() {}

    public static String render(Snapshot snapshot) {
        var sheet = snapshot.handover();
        var materials = snapshot.materials();
        var output = new StringBuilder("# 实验交接单\n\n");
        output.append("- 交接单版本：").append(sheet.version()).append("\n")
                .append("- 材料版本：").append(sheet.materialVersion()).append("\n")
                .append("- 确认时间：").append(sheet.confirmedAt()).append("\n")
                .append("- 确认人：").append(sheet.confirmedBy()).append("\n")
                .append("- 交接目标：").append(materials.goal()).append("\n")
                .append("- 材料类型：").append(materials.simulated() ? "模拟" : "实验记录").append("\n\n");
        block(output, "实验名称", materials.name());
        block(output, "启动命令", materials.launchCommand());
        block(output, "配置", materials.configSummary());
        block(output, "选定的续跑权重", materials.selectedCheckpoint());

        output.append("## 实验事实\n\n");
        for (Entry entry : sheet.draft().facts()) {
            entry(output, entry);
        }
        output.append("## 操作建议\n\n");
        for (Entry entry : sheet.draft().suggestions()) {
            entry(output, entry);
        }
        var note = sheet.draft().modelNote();
        if (note != null) {
            block(output, "模型归纳（供核对）", note.text() + "\n\n日志原文：\n" + note.logQuote()
                    + "\n\n参考段落：\n" + note.knowledgeSource() + " · " + note.knowledgeLocator());
        }
        return output.toString();
    }

    private static void entry(StringBuilder output, Entry entry) {
        var evidence = entry.evidence();
        fence(output, entry.text() + "\n\n出处：" + evidence.source() + " · " + evidence.locator()
                + "\n\n原文：\n" + evidence.excerpt());
    }

    private static void block(StringBuilder output, String heading, String text) {
        if (text != null && !text.isBlank()) {
            output.append("## ").append(heading).append("\n\n");
            fence(output, text);
        }
    }

    private static void fence(StringBuilder output, String text) {
        int longest = 2;
        int run = 0;
        for (int index = 0; index < text.length(); index++) {
            run = text.charAt(index) == '~' ? run + 1 : 0;
            longest = Math.max(longest, run);
        }
        String delimiter = "~".repeat(longest + 1);
        output.append(delimiter).append("text\n").append(text).append("\n").append(delimiter).append("\n\n");
    }
}
