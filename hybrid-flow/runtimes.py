"""Build named test environments from committed manifests. Run proposals offline."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile

import guard
from projects import git, allowed

PROFILES={
    "unittest":(".py",),"pytest":(".py",),
    "npm":(".js",".jsx",".ts",".tsx",".mjs",".cjs",".mts",".cts"),
    "maven":(".java",".kt"),"gradle":(".java",".kt",".groovy"),
    "android":(".java",".kt")}
PROFILES["pnpm"]=PROFILES["npm"]
BASES={"npm":"node:22-alpine","pnpm":"node:22-alpine",
       "maven":"maven:3.9-eclipse-temurin-17","gradle":"gradle:8-jdk17"}
MANIFESTS={"pytest":{"requirements.txt","requirements-dev.txt","pyproject.toml","pytest.ini","setup.cfg"},
           "npm":{"package.json","package-lock.json","npm-shrinkwrap.json"},
           "pnpm":{"package.json","pnpm-lock.yaml","pnpm-workspace.yaml"},
           "maven":{"pom.xml"},
           "gradle":{"build.gradle","build.gradle.kts","settings.gradle","settings.gradle.kts",
                     "libs.versions.toml","gradle.lockfile","AndroidManifest.xml"}}
MANIFESTS["android"]=MANIFESTS["gradle"]
SHA=r"sha256:[a-f0-9]{64}"


def detect(root):
    names={p.decode(errors="replace") for p in git(root,"ls-tree","-rz","--name-only","HEAD").split(b"\0") if p}
    result=[]
    if {"build.gradle","build.gradle.kts","settings.gradle","settings.gradle.kts"} & names:
        result.append("android" if any(n.endswith("/AndroidManifest.xml") for n in names) else "gradle")
    if "pom.xml" in names:
        result.append("maven")
    if "package.json" in names:
        result.append("pnpm" if "pnpm-lock.yaml" in names else "npm")
    if any(n.endswith(".py") for n in names):
        pytest=any(Path(p).name in MANIFESTS["pytest"] or Path(p).name=="conftest.py" for p in names)
        result.extend(["pytest","unittest"] if pytest else ["unittest","pytest"])
    return result


TEST_PREFIX=re.compile(r"^(?:tests?(?:[._-]|$)|conftest(?:[._-]|$)|(?:setup|jest|vite|vitest|next|babel|eslint)\.)")
TEST_SUFFIX=re.compile(r"[._-](?:tests?|specs?|testcase|config|d)$")
CAMEL_TEST=re.compile(r"^Test[A-Z0-9]|[a-z0-9](?:Tests?|Spec|TestCase)$")


def editable(path,profile):
    p=Path(path)
    stem=p.stem.casefold()
    return (allowed(path,False) and p.suffix in PROFILES[profile]
            and not set(map(str.casefold,p.parts[:-1])) & {"test","tests","androidtest","testfixtures","__tests__","spec","__mocks__","buildsrc","gradle","scripts"}
            and not TEST_PREFIX.match(stem)
            and not TEST_SUFFIX.search(stem)
            and not CAMEL_TEST.search(p.stem)
            and p.name not in ("setup.py","module-info.java"))


SAFE_DOTFILES={".eslintrc",".eslintrc.json",".eslintrc.js",".eslintrc.cjs",".eslintrc.yml",".eslintrc.yaml",
               ".prettierrc",".prettierrc.json",".prettierrc.js",".prettierrc.cjs",
               ".babelrc",".babelrc.json",".flake8",".nvmrc",".python-version"}


def safe_dotfile(name,profile):
    if profile=="unittest" or not name or not name.isprintable() or len(name)>220:
        return False
    p=Path(name)
    if p.is_absolute() or str(p)!=name or ".." in p.parts:
        return False
    from projects import BLOCK_DIRS
    if any(part.startswith(".") or part.casefold() in BLOCK_DIRS for part in p.parts[:-1]):
        return False
    return p.name in SAFE_DOTFILES


def include(name,profile):
    if profile=="unittest":
        return name.endswith(".py")
    if safe_dotfile(name,profile):
        return True
    return (Path(name).suffix in PROFILES[profile] or Path(name).name in MANIFESTS[profile]
            or Path(name).suffix.lower() in {".json",".html",".svg",".css",".scss",".xml",".yml",".yaml",
                                              ".properties",".sql",".graphql",".proto",".txt",".toml",
                                              ".png",".jpg",".webp",".woff",".woff2",".ico",".pro"})


def manifests(root,ref,profile):
    files={}
    total=0
    for line in git(root,"ls-tree","-rlz",ref).split(b"\0"):
        if not line:
            continue
        meta,path=line.split(b"\t",1)
        name=path.decode(errors="replace")
        if Path(name).name not in MANIFESTS[profile] or not allowed(name,False):
            continue
        mode,kind,oid,size=meta.split()
        if mode not in (b"100644",b"100755") or kind!=b"blob":
            raise ValueError("Manifest cần là file Git thường.")
        total+=int(size)
        if total>8*1024**2 or len(files)>=150:
            raise ValueError("Quá nhiều dữ liệu cấu hình build.")
        blob=git(root,"cat-file","blob",oid.decode())
        if guard.unsafe(blob.decode()):
            raise ValueError("Manifest có dấu hiệu chứa khóa. Kiểm tra "+name)
        files[name]=blob
    return files


def fingerprint(files):
    return guard.fingerprint({k:hashlib.sha256(v).hexdigest() for k,v in files.items()})


def validate(runtime):
    if not runtime:
        return "unittest"
    if (not isinstance(runtime,dict) or set(runtime)!={"profile","image","manifest"}
            or runtime["profile"] not in MANIFESTS or not re.fullmatch(SHA,runtime["image"])
            or not re.fullmatch("[a-f0-9]{64}",runtime["manifest"])):
        raise ValueError("Môi trường kiểm thử chưa hợp lệ.")
    return runtime["profile"]


def check(root,ref,runtime):
    profile=validate(runtime)
    if runtime and fingerprint(manifests(root,ref,profile))!=runtime["manifest"]:
        raise ValueError("Dependencies đã đổi. Chạy lại thiết lập môi trường cho dự án.")
    return profile


def image_id(cmd,tag):
    value=subprocess.check_output(cmd+["image","inspect","--format","{{.Id}}",tag],timeout=20).decode().strip()
    if not re.fullmatch(SHA,value):
        raise ValueError("Không xác minh được image.")
    return value


REQ_LINE=re.compile(r"[A-Za-z0-9][A-Za-z0-9._,\[\]<>=!~ ;\"'()-]{0,200}")


def check_requirements(raw,name):
    for line in raw.decode().splitlines():
        entry=line.split("#",1)[0].strip()
        if not entry:
            continue
        if ("://" in entry or "@" in entry or entry.startswith("-")
                or not REQ_LINE.fullmatch(entry)):
            raise ValueError(f"{name} chứa dòng cài đặt không được phép cho bản build tự động.")


def recipe(profile,files):
    if profile=="pytest":
        parts=["python -m pip install --no-cache-dir pytest"]
        for n in ("requirements.txt","requirements-dev.txt"):
            if n in files:
                check_requirements(files[n],n)
                parts.append("-r "+n)
        cmd=" ".join(parts)
        if "pyproject.toml" in files:
            extract=(
                'python -c \'import pathlib,re,tomllib;'
                'd=tomllib.loads(pathlib.Path("pyproject.toml").read_text());'
                'p=d.get("project",{});o=p.get("optional-dependencies",{});'
                'deps=list(p.get("dependencies",[]))+[x for k in ("test","tests","dev") for x in o.get(k,[])];'
                'ok=lambda s:isinstance(s,str) and "://" not in s and "@" not in s and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._,\\[\\]<>=!~ ;\\\"()-]{0,200}",s.strip()));'
                'clean=[s.strip() for s in deps if ok(s)];'
                'pathlib.Path("/tmp/pyproject-reqs.txt").write_text("\\n".join(clean)+("\\n" if clean else ""))\' && '
                'if [ -s /tmp/pyproject-reqs.txt ]; then python -m pip install --no-cache-dir -r /tmp/pyproject-reqs.txt; fi'
            )
            cmd=cmd+" && "+extract
        return cmd
    if profile in ("npm","pnpm"):
        pkg=json.loads(files["package.json"])
        scripts=pkg.get("scripts",{})
        if not scripts.get("test") or "no test specified" in scripts["test"]:
            raise ValueError("package.json cần script test hoạt động.")
        if profile=="pnpm":
            return "npm install -g pnpm@10 && pnpm install --frozen-lockfile --ignore-scripts"
        if not {"package-lock.json","npm-shrinkwrap.json"} & files.keys():
            raise ValueError("Cần commit package-lock.json hoặc npm-shrinkwrap.json.")
        return "npm ci --ignore-scripts --no-audit --no-fund"
    if profile=="maven":
        return "mvn -B -Dmaven.repo.local=/opt/cache/m2 dependency:go-offline test -DskipTests"
    return ("printf '%s\\n' 'allprojects { afterEvaluate { p -> p.tasks.register(\"hybridCache\") { doLast { "
            "p.configurations.findAll { it.canBeResolved }.each { it.resolve() } } } } }' > /tmp/init.gradle && "
            "GRADLE_USER_HOME=/opt/cache/gradle gradle --no-daemon -I /tmp/init.gradle hybridCache")


def prepare(root,profile,image="",pull=True):
    import coding
    if profile not in detect(root):
        raise ValueError("Không nhận diện được cấu hình đã commit cho "+profile)
    if profile=="unittest":
        coding.docker(pull=pull)
        return {}
    files=manifests(root,"HEAD",profile)
    manifest=fingerprint(files)
    cmd=coding.engine()
    if image:
        if not re.fullmatch(r"[a-z0-9][a-zA-Z0-9./:_@-]{0,200}",image):
            raise ValueError("Tên image không hợp lệ.")
        identity=image_id(cmd,image)
        if profile=="android":
            subprocess.run(cmd+["run","--rm","--network=none","--read-only","--cap-drop=ALL",
                         "--user=65534:65534","--security-opt=no-new-privileges","--entrypoint=/bin/sh",
                         identity,"-c",'command -v gradle && test -d /opt/cache/gradle && '
                         'test -d "${ANDROID_HOME:-$ANDROID_SDK_ROOT}/platforms"'],check=True,timeout=30)
        return dict(profile=profile,manifest=manifest,image=identity)
    if profile=="android":
        raise ValueError("Chọn image Android có SDK, Gradle và cache phụ thuộc offline.")
    base=BASES.get(profile,coding.IMAGE)
    if pull:
        subprocess.run(cmd+["pull",base],timeout=600,check=True)
    # Only the approved build descriptors enter this connected phase.
    command=recipe(profile,files)
    dockerfile=(f"FROM {base}\nUSER root\nWORKDIR /opt/project\nCOPY . .\n"
                "RUN mkdir -p /opt/cache && "+command+" && chmod -R a+rX /opt/cache /opt/project\n")
    if profile=="maven":
        # Surefire chooses a test provider only after it sees test classes.
        dockerfile+="""RUN set -e; for spec in /opt/cache/m2/org/apache/maven/plugins/maven-surefire-plugin/*; do \
  [ -d "$spec" ] || continue; v=$(basename "$spec"); \
  for provider in junit4 junit-platform; do \
    if [ "$provider" = junit-platform ] && [ ! -d /opt/cache/m2/org/junit/platform ]; then continue; fi; \
    mvn -B -Dmaven.repo.local=/opt/cache/m2 dependency:get -Dartifact=org.apache.maven.surefire:surefire-$provider:$v; \
  done; done; chmod -R a+rX /opt/cache
"""
    buf=io.BytesIO()
    with tarfile.open(mode="w",fileobj=buf) as tar:
        for name,body in dict(files,Dockerfile=dockerfile.encode()).items():
            info=tarfile.TarInfo(name)
            info.size=len(body)
            tar.addfile(info,io.BytesIO(body))
    tag="hybrid-env-"+profile+":"+manifest[:24]
    subprocess.run(cmd+["build","-t",tag,"-"],input=buf.getvalue(),timeout=1200,check=True)
    return dict(profile=profile,manifest=manifest,image=image_id(cmd,tag))


JUNIT=r"""
find . -type f -name '*.xml' | grep -E '/(surefire-reports|test-results)/' > /tmp/reports
test -s /tmp/reports
total_cases=0
total_skipped=0
while IFS= read -r f; do
    stats=$(awk '{
        cases += gsub(/<testcase([ \t>\/]|$)/, "&")
        skipped += gsub(/<skipped([ \t>\/]|$)/, "&")
        if (/<(failure|error)([ \t>\/]|$)/ || /(failures|errors)="[1-9][0-9]*"/) bad = 1
    } END { printf "%d %d %d\n", bad + 0, cases + 0, skipped + 0 }' "$f")
    set -- $stats
    if [ "$1" -ne 0 ]; then exit 1; fi
    total_cases=$((total_cases + $2))
    total_skipped=$((total_skipped + $3))
done < /tmp/reports
if [ "$total_cases" -gt "$total_skipped" ]; then echo HYBRID_TESTS_PASSED; exit 0; fi
exit 1
"""


def command(profile):
    common="""set -e
export HOME=/tmp/home CI=true NEXT_TELEMETRY_DISABLED=1
mkdir -p "$HOME"
"""
    if profile=="pytest":
        return common+"""python -B -m pytest -q --junitxml=/tmp/pytest-junit.xml
awk '{
    cases += gsub(/<testcase([ \t>\/]|$)/, "&")
    skipped += gsub(/<skipped([ \t>\/]|$)/, "&")
    if (/<(failure|error)([ \t>\/]|$)/ || /(failures|errors)="[1-9][0-9]*"/) bad = 1
} END { exit (bad || cases <= skipped) ? 1 : 0 }' /tmp/pytest-junit.xml
echo HYBRID_TESTS_PASSED"""
    if profile in ("npm","pnpm"):
        return common+"""
if [ -d /opt/project/node_modules ]; then cp -R /opt/project/node_modules ./; fi
node -e 'if(!require("./package.json").scripts.test) process.exit(1)'
"""+f"""{profile} run test
for stage in lint build; do
    if node -e 'process.exit(require("./package.json").scripts[process.argv[1]] ? 0 : 1)' "$stage"; then
        {profile} run "$stage"
    fi
done
echo HYBRID_TESTS_PASSED"""
    if profile=="maven":
        return common+"""
mkdir /work/cache
cp -R /opt/cache/m2 /work/cache/
mvn -o -B -Dmaven.repo.local=/work/cache/m2 test
"""+JUNIT
    if profile not in ("gradle","android"):
        raise ValueError("Không hỗ trợ công cụ test.")
    targets="testDebugUnitTest assembleDebug" if profile=="android" else "test"
    artifact="find . -type f -path '*/outputs/apk/*' -name '*.apk' -size +0c | grep -q ." if profile=="android" else ""
    return common+"""
export GRADLE_USER_HOME=/work/cache
mkdir /work/cache
cp -R /opt/cache/gradle/. /work/cache/
gradle --offline --no-daemon --max-workers=2 """+targets+"\n"+artifact+"\n"+JUNIT
