# 科研训练排障扩展知识库

<!-- scope: general -->

## 梯度累积与等效批大小调整
<!-- issue: GPU_OOM -->

当单卡显存不足但模型收敛依赖较大 batch size 时，优先降低单步 micro-batch size 并开启梯度累积（gradient accumulation）保持等效批大小不变。核对 BatchNorm 是否需要改为 SyncBatchNorm 或 GroupNorm，并在调整后记录显存峰值与步耗时。

## 激活重计算与混合精度降显存
<!-- issue: GPU_OOM -->

若前向传播中间激活值占满显存，可检查是否启用了混合精度训练（bf16 或 fp16 AMP）及 gradient checkpointing。验证开启 checkpointing 后计算图是否出现 in-place 报错，同时对比验证集指标是否保持一致。

## 验证阶段未关闭梯度导致显存飙升
<!-- issue: GPU_OOM -->

若训练阶段正常、切入验证集评估时发生 CUDA OOM，检查验证循环是否包裹了 `torch.no_grad()` 或 `torch.inference_mode()`，以及是否在列表中直接累加了未调用 `.detach()` 或 `.item()` 的损失张量。

## 变长序列与长尾样本引发突发 OOM
<!-- issue: GPU_OOM -->

若训练在中途特定 step 突然出现显存不足，核对数据中是否存在超长文本、超高分辨率图像或异常点云导致单步张量暴增。检查 max_length 截断、按长度分桶采样以及 DataLoader 的 collate 填充策略。

## 优化器状态与多卡显存分布不均
<!-- issue: GPU_OOM -->

使用 AdamW 等维护一阶和二阶动量的优化器时，优化器状态占用远高于参数本身。多卡场景下如仅 0 号卡显存溢出，检查主进程是否在 GPU 0 上集中做了 loss 汇总、广播缓存或评估指标拼接。

## 显存碎片化与可扩展分配段排查
<!-- issue: GPU_OOM -->

当报错显示 reserved 显存远高于 allocated 显存但仍无法分配连续大块时，排查动态输入尺寸引发的显存碎片。可尝试记录 `torch.cuda.memory_summary()` 并测试配置 `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`。

## 多进程 DataLoader pin_memory 与显存预留
<!-- issue: GPU_OOM -->

高并发数据加载配合过大的 `prefetch_factor` 与 `pin_memory=True` 可能增加主机锁页内存及异步拷贝压力。复现时对比降低 `num_workers` 与关闭预取后的峰值显存变化。

## 相对路径与启动工作目录不一致
<!-- issue: FILE_NOT_FOUND -->

当报错中的路径为相对路径（如 `data/train.csv`）时，优先对比本次启动命令的实际工作目录（cwd）与上次成功运行目录。容器或调度器启动时常见工作目录切换导致相对路径失效，建议在配置中核对基准根目录参数。

## 共享存储与网络文件系统挂载校验
<!-- issue: FILE_NOT_FOUND -->

多机训练或容器作业报告找不到数据集目录时，检查计算节点是否正确挂载了 NFS、Lustre 或宿主机数据卷。确认只读挂载路径拼写、符号链接目标是否跨容器不可见以及节点间路径映射是否一致。

## 分片索引清单与缺失数据分片排查
<!-- issue: FILE_NOT_FOUND -->

读取大型分片数据集（WebDataset、Parquet、TFRecord 或 shard 列表）报 FileNotFoundError 时，核对索引清单文件里的路径是否包含已清理的旧版本分片，并确认数据预处理步骤是否完整写出全部编号分片。

## 预训练权重缓存与离线环境路径核查
<!-- issue: FILE_NOT_FOUND -->

在无外网计算节点加载预训练权重或分词器报错时，检查 `HF_HOME`、`TORCH_HOME` 或本地模型目录环境变量是否指向实际缓存路径，以及 `local_files_only` 配置下目录内权重文件名是否完整。

## 配置文件继承与命令行覆写路径错误
<!-- issue: FILE_NOT_FOUND -->

使用 YAML 继承（defaults / `_base_`）或 Hydra 覆写配置时，报错可能来自父级配置文件或引用的词表路径。导出本次运行展开后的最终配置，逐项核对其中声明的文件路径是否存在拼写或环境变量未展开问题。

## 续跑检查点路径失效或被轮转清理
<!-- issue: FILE_NOT_FOUND -->

从 `--resume` 启动续跑时若找不到 checkpoint 文件，检查上次作业是否触发了保留最近 N 个权重的自动清理策略，或目标文件是否仅保存在原计算节点的本地临时盘（`/tmp`）未同步至共享目录。

## 分布式仅主进程写盘与目录未预创建
<!-- issue: MISSING_ARTIFACT -->

多卡训练仅在 `rank == 0` 保存模型和评估文件。若产物清单缺失预期文件，确认主进程保存逻辑是否正常进入、输出目录是否提前创建（`exist_ok=True`），以及是否写到了其他节点的本地盘而非共享存储。

## 训练提前中断未到达保存周期
<!-- issue: MISSING_ARTIFACT -->

核对配置中的 `save_every_epochs` 或 `save_steps` 与日志里实际完成的最后一步。若前置异常（如显存溢出或数据读取失败）导致任务在第一个保存点前退出，产物缺失通常是提前终止的次生现象而非保存逻辑故障。

## 磁盘配额耗尽或静默写入截断
<!-- issue: MISSING_ARTIFACT -->

检查作业结束前输出目录所在分区的剩余空间与 inode 配额。部分脚本在保存权重或导出 ONNX/metrics 时捕获了写入异常仅打印警告，需检查日志末尾是否存在权限拒绝、只读文件系统或临时文件重命名失败记录。

## 最佳权重保存条件未触发排查
<!-- issue: MISSING_ARTIFACT -->

若只配置了按验证集指标刷新保存 `best.pt`，而验证指标未超过初始阈值或验证阶段被跳过，预期最佳权重文件将不会生成。核对日志中的验证指标曲线、比较方向（min/max）及早停配置。

## 输出目录路径变量与实验名拼写差异
<!-- issue: MISSING_ARTIFACT -->

检查脚本实际写入的 `output_dir` 是否附加了时间戳、随机种子或实验版本号子目录，导致与交接清单中的预期路径不一致。比对启动命令中的输出参数与日志打印的真实保存路径。

## 异步导出或后处理步骤未执行
<!-- issue: MISSING_ARTIFACT -->

对于训练完成后再运行评测导出（如 `metrics.json`、`export.pt`）的流水线，若主训练退出码为 0 但导出产物缺失，检查后处理脚本是否被条件分支跳过、后台异步线程是否在进程退出前被提前终止。

## 混合精度 FP16 梯度下溢与溢出核查
<!-- issue: NAN_LOSS -->

使用 FP16 混合精度训练出现 NaN loss 或梯度溢出时，优先检查是否使用了动态 `GradScaler`、初始 loss scale 是否过大，以及归一化层或 softmax 是否在低精度下发生数值溢出；具备硬件支持时优先对照测试 BF16。

## 学习率过高与缺少梯度裁剪导致发散
<!-- issue: NAN_LOSS -->

若训练初期或 warmup 结束后 loss 迅速飙升至 Inf/NaN，核对学习率与 batch size 的缩放关系，检查是否配置了 warmup 步数及 `clip_grad_norm_` 梯度裁剪，并回看发散前若干步的梯度范数日志。

## 脏数据标签异常与除零计算排查
<!-- issue: NAN_LOSS -->

若 NaN 在特定数据批次稳定复现，检查输入张量是否本身包含 NaN/Inf、归一化分母是否为零、交叉熵标签是否越界或全为 ignore_index。开启 `torch.autograd.set_detect_anomaly(True)` 定位首个产生非有限值的算子。

## 损失函数对数与开方边界数值稳定性
<!-- issue: NAN_LOSS -->

自定义损失函数中的 `log(x)`、`sqrt(x)` 或除法运算在输入逼近零点时极易产生 Inf 与反向传播 NaN。核对是否添加了 `eps` 保护或改用 `log_softmax`、`BCEWithLogitsLoss` 等数值稳定实现。

## 权重初始化不当与续跑加载优化器错配
<!-- issue: NAN_LOSS -->

加载部分预训练权重或从旧 checkpoint 续跑后立刻出现 NaN，检查是否存在未初始化的随机内存参数、学习率调度器步数与优化器动量状态不匹配，或新旧代码层结构微调导致的权重映射错位。

## 多卡集合通信超时与慢节点定位
<!-- issue: NCCL_TIMEOUT -->

出现 ProcessGroupNCCL watchdog 超时时，先对比各 rank 日志最后打印的步数与阶段，定位是某一节点数据加载/IO 慢、单卡故障挂起，还是某分支代码仅在部分 rank 上触发了 `all_reduce` 导致通信死锁。

## 条件分支不对称导致的 DDP 集合通信死锁
<!-- issue: NCCL_TIMEOUT -->

在分布式训练中，若早停判断、验证触发、异常样本跳过或日志同步仅在部分 rank 执行，会导致其余 rank 无限等待 barrier 或 all_reduce 直至超时。核对所有 rank 是否走过完全一致的通信原语序列。

## 网络接口绑定与跨机 NCCL 通信配置检查
<!-- issue: NCCL_TIMEOUT -->

多机训练首次集合通信即超时或报错时，核对 `NCCL_SOCKET_IFNAME`、`MASTER_ADDR`、防火墙端口放行及 RDMA/InfiniBand 网卡状态。可设置 `NCCL_DEBUG=INFO` 与 `TORCH_DISTRIBUTED_DEBUG=DETAIL` 复现并采集握手日志。

## 异步数据加载死锁与主进程评估耗时超限
<!-- issue: NCCL_TIMEOUT -->

当仅主进程（rank 0）在 epoch 末尾执行耗时的评测、可视化或大模型保存时，其他 rank 在下一个同步点等待可能超过默认 30 分钟的 NCCL timeout。检查主进程单点耗时，必要时拆分离线评估或适当调大 `timeout` 并同步心跳。

## 设备端断言与分类标签越界排查
<!-- issue: CUDA_ASSERT -->

触发 `CUDA error: device-side assert triggered` 时，最常见原因是分类标签超出 `[0, num_classes - 1]` 范围、嵌入层词表索引越界或负索引未映射为 `ignore_index`。核对数据集最大/最小标签值与模型输出类别数是否一致。

## 异步 CUDA 堆栈同步定位方法
<!-- issue: CUDA_ASSERT -->

由于 CUDA 核函数默认异步执行，日志里报错的 Python 行往往滞后于真正出错的算子。复现时设置环境变量 `CUDA_LAUNCH_BLOCKING=1` 强制同步执行，获取精确触发设备断言的算子位置与张量形状。

## 词表大小与 Tokenizer 特殊符号索引对齐
<!-- issue: CUDA_ASSERT -->

微调语言模型或多模态模型报设备断言或 `indexSelectLargeIndex` 错时，检查扩展特殊 token 后是否调用了 `resize_token_embeddings`，以及词表最大 token ID 是否小于嵌入表行数。

## 非法显存访问与自定义算子边界核查
<!-- issue: CUDA_ASSERT -->

出现 `illegal memory access` 或自定义 CUDA/Triton 核函数断言时，核对输入张量是否连续（`.contiguous()`）、数据类型与维度是否满足核函数假设，并对照驱动版本与 PyTorch 编译 CUDA 版本是否匹配。
