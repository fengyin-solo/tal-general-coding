#!/usr/bin/env python3
"""提交前红线检查（含 R1/R2/R3 深度质检要点）

用法：
    python check_submission.py <task_dir>

示例：
    python check_submission.py /absolute/path/to/task

检查项：
1. task.toml 合规（schema_version 顶层且 >= 1.3 / authors 字典列表 / allow_internet 必须显式为 true / 含 expert_time_estimate / timeout 合理 / category 合理 / difficulty 合理）
2. Dockerfile 合规（基础镜像锁 digest / 无 canary / 离线安装 / pip 包钉版本 pip_pinning / deb 原生包多架构选择）
3. agent 可见 starter 无 canary 或直接缺陷提示
4. solve.sh 不引用 solution/ 之外的文件（solve_references）
5. test.sh fail-closed：先写 0、EXIT/信号兜底、外层 timeout、最终只读
6. tests 中直接 subprocess 调用都有局部 timeout
7. tests AST 发现（函数式 / pytest / unittest.TestCase）
7. solution/golden.xlsx 和 tests/golden.xlsx 同时存在时内容一致
8. 多余文件检查（review/、系统缓存、编辑器/助手内部目录）
9. submission_notes.md 含且仅含一个合法题目类型
10. 面向提交文档的真实性、内部术语和单模板大规模数据风险
11. 最终题面行为矩阵、Oracle stdout 与逐项反证证据
"""
import argparse
import ast
import os
import re
import subprocess
import sys
import tomllib


AGENT_VISIBLE_SOURCE_NAMES = {"Dockerfile", "Makefile"}
AGENT_VISIBLE_SOURCE_SUFFIXES = {
    ".py", ".sh", ".bash", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs",
    ".java", ".c", ".cc", ".cpp", ".h", ".hpp", ".rb", ".php", ".pl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
}
STRONG_LEAK_HINTS = re.compile(
    r"\bknown[ _-]?(?:issue|bug)\b|\bintentional(?:ly)?[ _-]?(?:buggy|broken|incorrect)\b|"
    r"\b(?:bug|defect)\s*(?::|is\b|here\b)|\bfixme\b|\btodo\s*:\s*fix\b",
    re.IGNORECASE,
)
SUBPROCESS_WITH_TIMEOUT = {"run", "call", "check_call", "check_output"}
MIN_TASK_SCHEMA_VERSION = (1, 3)
SCHEMA_VERSION_PATTERN = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")
DEB_ARCH_PATTERN = re.compile(
    r"_(amd64|arm64|armhf|armv7|i386|ppc64el|s390x|riscv64|all)\.deb$"
)


def parse_schema_version(value):
    """Parse a numeric dotted schema version; return None when malformed."""
    if not isinstance(value, str):
        return None
    match = SCHEMA_VERSION_PATTERN.fullmatch(value.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups(default="0"))


TASK_CATEGORIES = {
    "A.1 代码开发 (Coding)",
    "A.2 编译构建 (Build & Compilation)",
    "A.3 版本控制 (Version Control)",
    "A.4 Web开发 (Web Development)",
    "A.5 软件测试 (Testing)",
    "A.6 调试与排错 (Debugging)",
    "A.7 API与集成 (API & Integration)",
    "A.8 文档处理 (Document Processing)",
    "B.1 系统配置 (System Configuration)",
    "B.2 网络管理 (Network Management)",
    "B.3 容器与虚拟化 (Container & Virtualization)",
    "B.4 日志与监控 (Logging & Monitoring)",
    "B.5 包管理 (Package Management)",
    "B.6 文件操作 (File Operations)",
    "B.7 自动化运维 (Automation)",
    "C.1 数据处理 (Data Processing)",
    "C.2 数据分析 (Data Analysis)",
    "C.3 数据可视化 (Visualization)",
    "C.4 机器学习训练 (ML Training)",
    "C.5 模型推理部署 (ML Inference)",
    "C.6 计算机视觉 (Computer Vision)",
    "C.7 自然语言处理 (NLP)",
    "C.8 数据工程 (Data Engineering)",
    "C.9 深度学习框架 (DL Frameworks)",
    "D.1 数值计算 (Numerical Computing)",
    "D.2 统计分析 (Statistical Analysis)",
    "D.3 物理模拟 (Physics Simulation)",
    "D.4 生物信息学 (Bioinformatics)",
    "D.5 地球科学 (Earth Science)",
    "D.6 天文与空间 (Astronomy)",
    "D.7 化学与材料 (Chemistry)",
    "D.8 仿真建模 (Simulation & Modeling)",
    "E.1 网络安全 (Network Security)",
    "E.2 应用安全 (Application Security)",
    "E.3 密码学 (Cryptography)",
    "E.4 数据安全 (Data Security)",
    "E.5 漏洞修复 (Vulnerability Fix)",
    "F.1 制造优化 (Manufacturing)",
    "F.2 能源系统 (Energy Systems)",
    "F.3 控制系统 (Control Systems)",
    "F.4 优化算法 (Optimization)",
    "F.5 规划调度 (Planning & Scheduling)",
    "F.6 金融建模 (Financial Modeling)",
    "G.1 游戏AI (Game AI)",
    "G.2 游戏开发 (Game Development)",
    "G.3 益智解谜 (Puzzles)",
    "G.4 多媒体处理 (Multimedia)",
    "H.1 数学问题 (Mathematics)",
    "H.2 个人助理 (Personal Assistant)",
    "H.3 通用工具 (General Tools)",
    "H.4 杂项 (Miscellaneous)",
}


def check_task_category(task_dir, issues):
    path = os.path.join(task_dir, "submission_notes.md")
    if not os.path.isfile(path):
        issues.append("❌ submission_notes.md 不存在，无法确认题目类型")
        return

    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    prefix = "> 题目类型："
    category_lines = [line for line in lines if line.startswith(prefix)]
    if not category_lines:
        issues.append("❌ submission_notes.md 缺少题目类型行（格式：> 题目类型：B.7 自动化运维 (Automation)）")
        return
    if len(category_lines) != 1:
        issues.append(f"❌ submission_notes.md 必须恰好有一个题目类型，当前有 {len(category_lines)} 个")
        return

    category = category_lines[0][len(prefix):]
    if category not in TASK_CATEGORIES:
        issues.append(f"❌ submission_notes.md 题目类型不在规定分类中: {category or '<空>'}")


def check_authenticity(task_dir, issues):
    """单题真实性门禁；多题横向相似度仍由独立脚本统一检查。"""
    checker = os.path.join(os.path.dirname(__file__), "check_authenticity.py")
    if not os.path.isfile(checker):
        issues.append("❌ 无法加载真实性检查器: scripts/check_authenticity.py 不存在")
        return
    result = subprocess.run(
        [sys.executable, "-B", checker, os.path.abspath(task_dir)],
        text=True,
        capture_output=True,
    )
    if result.returncode == 0:
        return
    if result.returncode == 2:
        issues.append(f"❌ 真实性检查器执行失败: {result.stdout.strip() or result.stderr.strip()}")
        return
    for line in result.stdout.splitlines():
        if line.startswith("ERROR:"):
            issues.append(f"❌ 真实性门禁: {line.removeprefix('ERROR:').strip()}")


def check_task_toml(task_dir, issues):
    path = os.path.join(task_dir, "task.toml")
    if not os.path.exists(path):
        issues.append("❌ task.toml 不存在")
        return
    src = open(path).read()
    try:
        config = tomllib.loads(src)
    except tomllib.TOMLDecodeError as exc:
        issues.append(f"❌ task.toml: TOML 解析失败: {exc}")
        return

    # 平台要求 task.toml 顶层 schema_version >= 1.3。不能依赖本地旧 Harbor
    # 默认的 1.1/1.2，也不能用 handle_version_rename 的遗留 version 别名。
    if "version" in config:
        issues.append(
            "❌ task.toml: 新题禁止使用遗留 version 字段；"
            "必须改为顶层 schema_version = \"1.3\" 或更高版本"
        )
    if "schema_version" not in config:
        issues.append("❌ task.toml: 缺少顶层 schema_version；平台要求至少为 1.3")
    else:
        schema_version = parse_schema_version(config.get("schema_version"))
        if schema_version is None:
            issues.append(
                "❌ task.toml: schema_version 必须是 \"1.3\" 形式的数字点分字符串"
            )
        elif schema_version < MIN_TASK_SCHEMA_VERSION:
            issues.append(
                "❌ task.toml: schema_version 必须至少为 1.3，"
                f"当前为 {config.get('schema_version')!r}"
            )

    # 版本字段不应在 [task] 里。
    task_section = config.get("task")
    if isinstance(task_section, dict) and ("schema_version" in task_section or "version" in task_section):
        issues.append("❌ task.toml: 版本字段不应放在 [task] 段里，必须在顶层")

    # [task] 段整体可选（TaskConfig.task 是 PackageInfo | None，缺失时 Harbor 回退用目录名）。
    # 但一旦写了 [task]，name 就是 pydantic 必填字段且必须 org/name 格式。
    task_name_match = re.search(r'(?ms)^\[task\]\s*(.*?)(?=^\[|\Z)', src)
    if not task_name_match:
        print(
            "  ℹ️  task.toml: 未声明 [task] 段；Harbor 会回退用目录名作为任务名。"
            "新题建议补 [task].name（org/name 格式），以便检索与登记"
        )
    else:
        name_match = re.search(r'^name\s*=\s*"([^"]*)"', task_name_match.group(1), re.MULTILINE)
        if not name_match:
            issues.append(
                "❌ task.toml: 声明了 [task] 但缺少必填字段 name"
                "（PackageInfo.name 是 Field(...)，org/name 格式，如 local/my-task）"
            )
        else:
            task_name = name_match.group(1)
            if "/" not in task_name or task_name.startswith((".", "/")) or ".." in task_name:
                issues.append(f"❌ task.toml: [task].name 必须是 org/name 格式且不含 '..': {task_name!r}")

    # keywords：影响检索与筛选，缺失只提示不阻断（平台提交流程不依赖它）
    keywords_match = re.search(r"(?ms)^keywords\s*=\s*\[(.*?)\]", src)
    if not keywords_match:
        print("  ℹ️  task.toml: 未声明 keywords（建议 3-8 个小写词，便于检索与筛选）")
    elif not keywords_match.group(1).strip():
        print("  ℹ️  task.toml: keywords 为空列表（建议 3-8 个小写词）")

    # authors 字典列表
    if re.search(r'authors\s*=\s*\[\s*"', src):
        issues.append("❌ task.toml: authors 是字符串列表，应改为 [{ name = \"xxx\" }]")
    inline_authors = re.search(r'authors\s*=\s*\[\s*\{', src)
    table_authors = re.search(r"(?m)^\s*\[\[(?:task\.)?authors\]\]", src)
    empty_authors = re.search(r"authors\s*=\s*\[\s*\]", src)
    if not (inline_authors or table_authors or empty_authors):
        issues.append(
            "⚠️  task.toml: authors 字段格式可能不对"
            "（应为 [{ name = \"xxx\" }]、[[task.authors]] 表数组，或 []）"
        )

    # allow_internet 必须显式为 true（不能 false，也不能省略）
    if re.search(r"allow_internet\s*=\s*false", src):
        issues.append("❌ task.toml: allow_internet 不能是 false（必须显式写 true）")
    elif not re.search(r"allow_internet\s*=\s*true", src):
        issues.append("❌ task.toml: 缺少 allow_internet = true（必须显式写出，不要省略）")

    metadata = config.get("metadata", {})
    difficulty = metadata.get("difficulty")
    if difficulty not in {"easy", "medium", "hard", "expert"}:
        issues.append("❌ task.toml: [metadata].difficulty 必须是 easy/medium/hard/expert（对应 L1/L2/L3/L4）")
    if "expert_time_estimate" not in metadata:
        if "expert_time_estimate" in config.get("agent", {}):
            issues.append("❌ task.toml: expert_time_estimate 放在 [agent] 会被忽略，必须移到 [metadata]")
        else:
            issues.append("❌ task.toml: [metadata] 缺少 expert_time_estimate 字段")

    # agent.timeout_sec 合理（不要过长）
    agent_timeout_match = re.search(r"\[agent\][^\[]*timeout_sec\s*=\s*(\d+)", src, re.DOTALL)
    if agent_timeout_match:
        timeout = int(agent_timeout_match.group(1))
        if timeout > 3600:
            issues.append(f"❌ task.toml: agent.timeout_sec = {timeout} 过长（> 1 小时）；新生成题目统一使用 3600")
        elif timeout != 3600:
            issues.append(
                f"⚠️  task.toml: agent.timeout_sec = {timeout}；"
                "新生成题目统一设置为 3600"
            )

    # category 检查（技术领域词，与 submission_notes.md 的题目类型是两件事）
    category_match = re.search(r'category\s*=\s*"([^"]+)"', src)
    if category_match:
        cat = category_match.group(1)
        if cat in {"fullstack", "terminal", "data", "other", "misc"}:
            issues.append(
                f'⚠️  task.toml: category = "{cat}" 过泛，'
                "建议用 data-engineering / devops / sre / backend 等具体领域词"
            )
    else:
        issues.append("⚠️  task.toml: [metadata] 缺少 category（建议 data-engineering / devops / sre / backend）")

    # tags 检查
    tags_match = re.search(r"tags\s*=\s*\[([^\]]+)\]", src)
    if tags_match:
        tags_str = tags_match.group(1)
        # 过泛的 tags
        if '"python"' in tags_str or '"report"' in tags_str:
            issues.append(f"⚠️  task.toml: tags 含过泛的词（python / report），建议换成具体技术栈")


def _is_comment_line(line):
    stripped = line.lstrip()
    return stripped.startswith(("#", "//", "/*", "*", "<!--"))


def check_agent_visible_leaks(task_dir, issues):
    """Flag strong defect-location hints in files visible to the solving agent."""
    environment = os.path.join(task_dir, "environment")
    if not os.path.isdir(environment):
        return
    for root, _, files in os.walk(environment):
        for filename in files:
            path = os.path.join(root, filename)
            suffix = os.path.splitext(filename)[1].lower()
            if filename not in AGENT_VISIBLE_SOURCE_NAMES and suffix not in AGENT_VISIBLE_SOURCE_SUFFIXES:
                continue
            try:
                if os.path.getsize(path) > 2 * 1024 * 1024:
                    continue
                lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
            except OSError:
                continue
            for line_number, line in enumerate(lines, 1):
                if not _is_comment_line(line):
                    continue
                match = STRONG_LEAK_HINTS.search(line)
                if match:
                    rel = os.path.relpath(path, task_dir)
                    issues.append(
                        f"❌ {rel}:{line_number}: agent 可见注释含强缺陷提示 {match.group(0)!r}；"
                        "必须改成正常接口说明或删除，不能定位/解释待修缺陷"
                    )


def _subprocess_call_name(node):
    if not isinstance(node.func, ast.Attribute) or not isinstance(node.func.value, ast.Name):
        return None
    if node.func.value.id != "subprocess":
        return None
    return node.func.attr


def check_subprocess_timeouts(task_dir, issues):
    tests_dir = os.path.join(task_dir, "tests")
    if not os.path.isdir(tests_dir):
        return
    for root, _, files in os.walk(tests_dir):
        for filename in files:
            if not filename.endswith(".py"):
                continue
            path = os.path.join(root, filename)
            try:
                tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
            except (OSError, SyntaxError):
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = _subprocess_call_name(node)
                if name in SUBPROCESS_WITH_TIMEOUT and not any(keyword.arg == "timeout" for keyword in node.keywords):
                    rel = os.path.relpath(path, task_dir)
                    issues.append(f"❌ {rel}:{node.lineno}: subprocess.{name} 缺少局部 timeout")
                elif name == "Popen":
                    rel = os.path.relpath(path, task_dir)
                    issues.append(
                        f"⚠️  {rel}:{node.lineno}: subprocess.Popen 需人工确认 communicate/wait 有 timeout，"
                        "且超时后会终止整个子进程组"
                    )


def check_dockerfile(task_dir, issues):
    path = os.path.join(task_dir, "environment", "Dockerfile")
    if not os.path.exists(path):
        issues.append("❌ environment/Dockerfile 不存在")
        return
    src = open(path).read()

    # canary 不应该在（R3 质检会判"模板化流水线残留"）
    if "terminal-bench-canary" in src or "BENCHMARK DATA SHOULD NEVER APPEAR" in src:
        issues.append("❌ Dockerfile: 含 terminal-bench-canary，R3 质检会判合成风险，必须删除")

    # 基础镜像锁 digest
    from_match = re.search(r"^FROM\s+(\S+)", src, re.MULTILINE)
    if from_match:
        image = from_match.group(1)
        if "@sha256:" not in image:
            issues.append(f"❌ Dockerfile: 基础镜像没用 digest 锁定 ({image})")
        # 检查是否含补丁版本
        if ":" in image:
            tag = image.split(":")[1].split("@")[0]
            if tag.count(".") < 2:
                issues.append(f"❌ Dockerfile: 基础镜像没锁补丁版本 ({tag}，应类似 3.13.15)")

    # 如果用 pip install，必须 --no-index
    if "pip install" in src and "--no-index" not in src:
        issues.append("⚠️  Dockerfile: 用 pip install 但没用 --no-index（如果环境离线会失败）")

    # pip install 必须钉版本（pip_pinning 质检项）
    # 例外：--find-links 离线 wheel 场景（wheel 文件名自带版本号）
    for m in re.finditer(r"pip install\s+([^\n]+)", src):
        pip_args = m.group(1)
        # 离线 wheel 场景跳过（wheel 文件名自带版本号）
        if "--find-links" in pip_args:
            continue
        # 跳过 -r requirements.txt 场景
        if "-r " in pip_args:
            continue
        # 提取包名 token（跳过 --flag 和 --flag value）
        tokens = pip_args.split()
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith("--"):
                # 带值的 flag（如 --index-url）跳过下一个 token
                if tok in ("--index-url", "--extra-index-url", "--target", "--prefix"):
                    i += 2
                else:
                    i += 1
                continue
            if tok.startswith("-"):
                i += 1
                continue
            # 这是一个包名 token
            if "==" not in tok and not tok.endswith(".whl") and not tok.endswith(".tar.gz"):
                issues.append(f"❌ Dockerfile: pip 包未钉版本: {tok}（应写 pkg==x.y.z，pip_pinning 质检项会 fail）")
            i += 1

    # 原生 deb 包必须覆盖本机与平台的常见架构，并按构建架构选择。
    # 仅在本机 Apple Silicon 上跑通 Oracle 不能证明平台 amd64 构建可用。
    deb_files = []
    for root, _, files in os.walk(os.path.join(task_dir, "environment")):
        deb_files.extend(os.path.join(root, name) for name in files if name.endswith(".deb"))
    if deb_files:
        deb_archs = set()
        for deb_path in deb_files:
            match = DEB_ARCH_PATTERN.search(os.path.basename(deb_path))
            if not match:
                rel = os.path.relpath(deb_path, task_dir)
                issues.append(f"❌ Dockerfile: deb 资产文件名缺少可识别架构后缀: {rel}")
                continue
            deb_archs.add(match.group(1))

        specific_archs = deb_archs - {"all"}
        missing_archs = {"amd64", "arm64"} - specific_archs if specific_archs else set()
        if missing_archs:
            issues.append(
                "❌ Dockerfile: deb 资产缺少架构 "
                f"{', '.join(sorted(missing_archs))}；平台 amd64 与 Apple Silicon 本机 arm64 "
                "都必须能构建，需同时打包两套同版本 deb"
            )

        uses_build_arch = "dpkg --print-architecture" in src or "TARGETARCH" in src
        selects_build_arch = bool(
            re.search(r"dpkg\s+-i[^\n]*\$\{?(?:ARCH|TARGETARCH)\}?", src)
        )
        if specific_archs and not (uses_build_arch and selects_build_arch):
            issues.append(
                "❌ Dockerfile: 安装 deb 时必须用 dpkg --print-architecture（或 TARGETARCH）"
                "选择当前架构包，不能 dpkg -i *.deb"
            )

    # /logs/verifier 权限
    if "/logs/verifier" not in src:
        issues.append("⚠️  Dockerfile: 未创建 /logs/verifier 目录")


def check_solve_sh(task_dir, issues):
    path = os.path.join(task_dir, "solution", "solve.sh")
    if not os.path.exists(path):
        issues.append("❌ solution/solve.sh 不存在")
        return
    src = open(path).read()
    if "terminal-bench-canary" in src or "BENCHMARK DATA SHOULD NEVER APPEAR" in src:
        issues.append("❌ solution/solve.sh: 含 terminal-bench-canary，R3 质检会判合成风险，必须删除")

    # solve_references 检查：solve.sh 不应引用 solution/ 之外的文件路径
    # （agent 应该产出的文件，如 /app/convert.py，不能被 solve.sh 直接依赖）
    # 允许的引用：/logs/（verifier 输出）、/solution/、/tmp/、系统路径
    suspicious_refs = re.findall(r"\b(?:cat|cp|source|python3?|bash|sh)\s+(/(?:app|data|output|home|opt|srv|var)/\S+)", src)
    for ref in suspicious_refs:
        # 如果是写入操作（> 或 heredoc 目标），不算引用
        # 简单启发：检查该行是否是重定向写入
        line_match = re.search(rf"^[^\n]*{re.escape(ref)}[^\n]*$", src, re.MULTILINE)
        if line_match and re.search(r">\s*" + re.escape(ref), line_match.group(0)):
            continue  # 是写入目标，OK
        issues.append(f"⚠️  solution/solve.sh: 引用了 solution/ 之外的路径 {ref}（R3 solve_references 会警告；应改为 heredoc 写入或从 solution/ 复制）")


def check_test_sh(task_dir, issues):
    path = os.path.join(task_dir, "tests", "test.sh")
    if not os.path.exists(path):
        issues.append("❌ tests/test.sh 不存在")
        return
    src = open(path, encoding="utf-8", errors="replace").read()
    if "terminal-bench-canary" in src or "BENCHMARK DATA SHOULD NEVER APPEAR" in src:
        issues.append("❌ tests/test.sh: 含 terminal-bench-canary，R3 质检会判合成风险，必须删除")
    if "/logs/verifier/reward.txt" not in src and "REWARD_FILE" not in src:
        issues.append("❌ tests/test.sh: 未写 /logs/verifier/reward.txt")
    if not re.search(r"^set -euo pipefail\s*$", src, re.MULTILINE):
        issues.append("❌ tests/test.sh: 必须包含独立一行 set -euo pipefail")

    # Fail-closed: an unconditional top-level zero write must occur before tests.
    zero_init = re.search(
        r"^(?:write_reward\s+[\"']?0(?:\.0+)?[\"']?|(?:echo|printf)\b[^\n]*\b0(?:\.0+)?\b[^\n]*(?:reward\.txt|REWARD_FILE))\s*$",
        src,
        re.MULTILINE,
    )
    if not zero_init:
        issues.append("❌ tests/test.sh: 必须在任何测试前以顶层语句覆盖 reward 为 0")
    else:
        test_runner = re.search(
            r"^(?:timeout\b|(?:python3?|pytest|bash|sh)\b[^\n]*(?:test|verifier))",
            src,
            re.MULTILINE,
        )
        if test_runner and zero_init.start() > test_runner.start():
            issues.append("❌ tests/test.sh: reward=0 的顶层初始化出现在测试启动之后")
    if not re.search(r"^trap\s+.+\bEXIT\b", src, re.MULTILINE):
        issues.append("❌ tests/test.sh: 缺少 EXIT 失败兜底，异常退出时必须保持 reward=0")
    signal_trap = re.search(
        r"^trap\s+.+(?=.*\bINT\b)(?=.*\bTERM\b)(?=.*\bHUP\b).*$",
        src,
        re.MULTILINE,
    )
    if not signal_trap:
        issues.append("❌ tests/test.sh: 缺少 INT/TERM/HUP 信号兜底")
    if not re.search(r"\btimeout\b", src):
        issues.append("❌ tests/test.sh: 缺少小于 verifier 总时限的外层硬 timeout")

    # 防 reward hack：写 reward 后必须 chmod。
    if "reward" in src and not re.search(r"chmod\s+0444\b", src):
        issues.append("❌ tests/test.sh: 写 reward 后未 chmod 0444（agent 可启动后台进程篡改 reward）")


def discover_test_names(path):
    """Discover function, pytest-style method, and unittest-style method tests."""
    try:
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    except (OSError, SyntaxError) as exc:
        return set(), str(exc)
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    names.add(f"{node.name}.{child.name}")
    return names, None


def check_test_outputs(task_dir, issues):
    path = os.path.join(task_dir, "tests", "test_outputs.py")
    if not os.path.exists(path):
        issues.append("⚠️  tests/test_outputs.py 不存在（如果只用 test.sh 也可以）")
        return
    tests, error = discover_test_names(path)
    if error:
        issues.append(f"❌ tests/test_outputs.py 无法通过 AST 解析: {error}")
        return
    n_tests = len(tests)
    if n_tests < 3:
        issues.append(f"⚠️  tests/test_outputs.py: 只有 {n_tests} 个测试用例（推荐 ≥5）")
    print(f"  ℹ️  test_outputs.py 有 {n_tests} 个测试用例")


def check_test_quality(task_dir, issues, legacy_tests=False):
    """测试代码质量静态检查（断言下沉、条件逻辑、命名、docstring 契约锚定等）。

    这些规则来自业界测试反模式清单，直接对应平台质检的 behavior_in_tests 与
    informative_test_structure 两个维度：质检员读测试代码时要能直接看到
    「题面规则 → 测试证据」的映射。
    """
    checker = os.path.join(os.path.dirname(__file__), "check_test_quality.py")
    if not os.path.isfile(checker):
        issues.append("❌ 无法加载测试质量检查器: scripts/check_test_quality.py 不存在")
        return
    command = [sys.executable, "-B", checker, os.path.abspath(task_dir)]
    if legacy_tests:
        command.append("--legacy-tests")
    result = subprocess.run(command, text=True, capture_output=True)
    if result.stdout.strip():
        print(result.stdout.rstrip())
    if result.returncode == 2:
        issues.append(f"❌ 测试质量检查器执行失败: {result.stderr.strip()}")
        return
    for line in result.stdout.splitlines():
        if line.startswith("❌") or line.startswith("⚠️"):
            issues.append(line)


def check_behavior_coverage(task_dir, matrix, oracle_stdout, mutation_evidence, skip, issues, nop_stdout=None):
    values = (matrix, oracle_stdout, mutation_evidence)
    if skip:
        if any(values):
            issues.append("❌ --skip-behavior-coverage 不能与行为覆盖证据参数同时使用")
        else:
            print("  ⚠️  已跳过行为覆盖审计；该模式只用于中间态静态检查，不能作为最终交付证据")
        return
    if not any(values):
        issues.append("❌ 缺少行为覆盖证据；必须提供 --coverage-matrix、--oracle-stdout 和 --mutation-evidence（中间态检查才可显式使用 --skip-behavior-coverage）")
        return
    if not all(values):
        issues.append("❌ 行为覆盖审计参数必须同时提供 --coverage-matrix、--oracle-stdout 和 --mutation-evidence")
        return
    checker = os.path.join(os.path.dirname(__file__), "check_behavior_coverage.py")
    command = [
        sys.executable,
        "-B",
        checker,
        os.path.abspath(task_dir),
        "--matrix",
        os.path.abspath(matrix),
        "--oracle-stdout",
        os.path.abspath(oracle_stdout),
        "--mutation-evidence",
        os.path.abspath(mutation_evidence),
    ]
    if nop_stdout:
        command.extend(["--nop-stdout", os.path.abspath(nop_stdout)])
    result = subprocess.run(command, text=True, capture_output=True)
    if result.stdout.strip():
        print(result.stdout.rstrip())
    if result.returncode != 0:
        issues.append("❌ 行为覆盖审计未通过")


def check_golden_consistency(task_dir, issues):
    sol_golden = os.path.join(task_dir, "solution", "golden.xlsx")
    test_golden = os.path.join(task_dir, "tests", "golden.xlsx")
    # golden 可只存在于 verifier 一侧，也可以完全不使用；仅在两份都存在时比对。
    if not (os.path.exists(sol_golden) and os.path.exists(test_golden)):
        return

    # 用 md5 对比
    import hashlib
    md5_sol = hashlib.md5(open(sol_golden, "rb").read()).hexdigest()
    md5_test = hashlib.md5(open(test_golden, "rb").read()).hexdigest()
    if md5_sol != md5_test:
        issues.append("❌ solution/golden.xlsx 和 tests/golden.xlsx 内容不一致")


def check_extra_files(task_dir, issues):
    # review/ 目录是多余的
    review_dir = os.path.join(task_dir, "review")
    if os.path.isdir(review_dir):
        issues.append("⚠️  review/ 目录是多余的（不参与构建、运行或验证），建议删除")

    # solution/golden.xlsx 是否多余（取决于 tests 是否已有一份）
    sol_golden = os.path.join(task_dir, "solution", "golden.xlsx")
    test_golden = os.path.join(task_dir, "tests", "golden.xlsx")
    if os.path.exists(sol_golden) and os.path.exists(test_golden):
        issues.append("⚠️  solution/golden.xlsx 和 tests/golden.xlsx 同时存在，可能多余（看场景决定，多数情况只留 tests/golden.xlsx）")

    forbidden_dirs = {"__pycache__", ".kunlunxiaozhi", ".idea", ".vscode"}
    reported_dirs = set()
    for root, dirs, files in os.walk(task_dir):
        for dirname in dirs:
            if dirname in forbidden_dirs:
                rel = os.path.relpath(os.path.join(root, dirname), task_dir)
                if rel not in reported_dirs:
                    issues.append(f"❌ 多余目录: {rel}/（提交前必须删除）")
                    reported_dirs.add(rel)
        for filename in files:
            if filename == ".DS_Store" or filename.endswith(".pyc"):
                rel = os.path.relpath(os.path.join(root, filename), task_dir)
                issues.append(f"❌ 多余文件: {rel}（提交前必须删除）")


def check_init_xlsx(task_dir, issues):
    path = os.path.join(task_dir, "environment", "sheet", "init.xlsx")
    instruction = os.path.join(task_dir, "instruction.md")
    tests = os.path.join(task_dir, "tests", "test_outputs.py")
    referenced = ""
    for candidate in (instruction, tests):
        if os.path.isfile(candidate):
            referenced += open(candidate, encoding="utf-8", errors="replace").read().lower()
    needs_excel = any(token in referenced for token in (".xlsx", "excel", "openpyxl"))
    if needs_excel and not os.path.exists(path):
        issues.append("⚠️  environment/sheet/init.xlsx 不存在（如果场景不需要 Excel 可忽略）")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task_dir", help="题目目录")
    parser.add_argument("--coverage-matrix", help="项目目录外的 coverage-matrix.json")
    parser.add_argument("--oracle-stdout", help="Harbor Oracle verifier/test-stdout.txt")
    parser.add_argument("--nop-stdout", help="Harbor NOP verifier/test-stdout.txt（用于 FAIL_TO_PASS/PASS_TO_PASS 极性校验）")
    parser.add_argument("--mutation-evidence", help="逐项反证 JSONL")
    parser.add_argument(
        "--skip-behavior-coverage",
        action="store_true",
        help="仅用于题目尚未冻结时的中间态静态检查；最终交付禁止使用",
    )
    parser.add_argument(
        "--legacy-tests",
        action="store_true",
        help="过渡期模式：测试代码质量检查降级为警告，仅用于历史题目；新题不要使用",
    )
    args = parser.parse_args()

    task_dir = os.path.abspath(args.task_dir)
    if not os.path.isdir(task_dir):
        print(f"❌ 目录不存在: {task_dir}")
        sys.exit(1)

    print(f"=== 检查题目: {task_dir} ===\n")

    issues = []
    check_task_toml(task_dir, issues)
    check_dockerfile(task_dir, issues)
    check_agent_visible_leaks(task_dir, issues)
    check_solve_sh(task_dir, issues)
    check_test_sh(task_dir, issues)
    check_subprocess_timeouts(task_dir, issues)
    check_test_quality(task_dir, issues, args.legacy_tests)
    check_test_outputs(task_dir, issues)
    check_behavior_coverage(
        task_dir,
        args.coverage_matrix,
        args.oracle_stdout,
        args.mutation_evidence,
        args.skip_behavior_coverage,
        issues,
        nop_stdout=args.nop_stdout,
    )
    check_golden_consistency(task_dir, issues)
    check_extra_files(task_dir, issues)
    check_init_xlsx(task_dir, issues)
    check_task_category(task_dir, issues)
    check_authenticity(task_dir, issues)

    print()
    if not issues:
        print("✅ 全部检查通过")
        sys.exit(0)
    else:
        print(f"=== 发现 {len(issues)} 个问题 ===\n")
        for issue in issues:
            print(issue)
        # 区分严重等级
        errors = [i for i in issues if i.startswith("❌")]
        warnings = [i for i in issues if i.startswith("⚠️")]
        print(f"\n错误 {len(errors)} / 警告 {len(warnings)}")
        if errors:
            sys.exit(1)
        else:
            sys.exit(0)


if __name__ == "__main__":
    main()
