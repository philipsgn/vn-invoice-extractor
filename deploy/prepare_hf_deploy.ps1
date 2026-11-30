param(
    [string]$HfUser = "philipsgn",
    [string]$SpaceName = "vnextract",
    [string]$Branch = "hf-space"
)

$ErrorActionPreference = "Stop"

Write-Host "=== VNExtract: Prepare Hugging Face Spaces Branch ($Branch) ===" -ForegroundColor Cyan

# 1. Ensure clean main working tree
$dirty = git status --porcelain --untracked-files=no
if ($dirty) {
    Write-Error "Working tree is not clean. Commit or stash changes on main first."
    exit 1
}

# 2. Check Git LFS
git lfs version | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Git LFS is required (`git lfs install`)."
    exit 1
}

# 3. Verify local model weights exist
$reqPaths = @(
    "models/layoutlmv3_all_in_one/model.safetensors",
    "models/vietocr/vgg_transformer.pth"
)
foreach ($p in $reqPaths) {
    if (-not (Test-Path $p)) {
        Write-Error "Missing required model weight: $p"
        exit 1
    }
}

$origBranch = (git rev-parse --abbrev-ref HEAD).Trim()

try {
    # 4. Recreate clean deploy branch from current HEAD
    git checkout -B $Branch
    git lfs install

    # 5. Track model weights with Git LFS on this deploy branch only
    git lfs track "models/**/*.safetensors" "models/**/*.bin" "models/**/*.pth"
    git add .gitattributes

    # 6. Prepend HF Spaces YAML frontmatter to README.md on deploy branch
    $readmePath = "README.md"
    $readmeContent = Get-Content -Path $readmePath -Raw -Encoding UTF8
    if (-not $readmeContent.StartsWith("---`n")) {
        $yamlHeader = @"
---
title: VNExtract
emoji: 📄
colorFrom: teal
colorTo: emerald
sdk: docker
app_port: 7860
---

"@
        [System.IO.File]::WriteAllText((Resolve-Path $readmePath), $yamlHeader + $readmeContent, [System.Text.UTF8Encoding]::new($false))
    }

    # 7. Force-add only runtime model weights (excluding qwen_gguf if not needed)
    git add -f models/layoutlmv3_all_in_one models/vietocr README.md
    git commit -m "Package VNExtract HF Spaces deploy branch (LFS weights + YAML header)"

    # 8. Configure hf remote if missing
    $hfUrl = "https://huggingface.co/spaces/$HfUser/$SpaceName"
    $remotes = git remote
    if ($remotes -contains "hf") {
        git remote set-url hf $hfUrl
    } else {
        git remote add hf $hfUrl
    }

    Write-Host "`n[OK] Branch '$Branch' ready! Run the command below to push to Hugging Face Spaces:" -ForegroundColor Green
    Write-Host "     git push hf $Branch`:main --force" -ForegroundColor Yellow
}
finally {
    git checkout $origBranch | Out-Null
}
