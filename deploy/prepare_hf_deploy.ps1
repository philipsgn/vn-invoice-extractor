[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$HfUser,
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$SpaceName,
    [string]$Branch = "hf-space"
)

$ErrorActionPreference = "Stop"

Write-Host "=== VNExtract: Prepare Gradio / ZeroGPU Space branch ($Branch) ===" -ForegroundColor Cyan

# 1. Require a clean main checkout and disallow overwriting main.
if ($Branch -eq "main") { throw "Refusing to overwrite main branch." }
$dirty = git status --porcelain
if ($LASTEXITCODE -ne 0) { throw "Unable to inspect Git working tree." }
if ($dirty) { throw "Working tree is not clean. Commit or stash changes on main first." }
$currentBranch = (git branch --show-current).Trim()
if ($currentBranch -ne "main") { throw "Run this script from main (current branch: $currentBranch)." }

# 2. Check Git LFS and hydrated model artifacts before creating the staging worktree.
git lfs version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Git LFS is required (git lfs install)." }
$reqPaths = @(
    "models/layoutlmv3_all_in_one/model.safetensors",
    "models/vietocr/vgg_transformer.pth"
)
foreach ($p in $reqPaths) {
    if (-not (Test-Path $p)) { throw "Missing required model weight: $p" }
    $item = Get-Item $p
    if ($item.Length -lt 512) {
        $firstLine = Get-Content -Path $p -TotalCount 1 -ErrorAction SilentlyContinue
        if ($firstLine -like "version https://git-lfs.github.com/spec/v1*") {
            throw "Model weight '$p' is an unhydrated Git LFS pointer; hydrate binary weights before packaging."
        }
    }
}

$repoRoot = (Get-Location).Path
$readmePath = Join-Path $repoRoot "README.md"
$readmeContent = Get-Content -Path $readmePath -Raw -Encoding UTF8
$body = $readmeContent
if ($readmeContent.StartsWith("---")) {
    $end = [regex]::Match($readmeContent, "(?m)^---\s*$", [System.Text.RegularExpressions.RegexOptions]::None)
    if ($end.Success) {
        $second = [regex]::Match($readmeContent.Substring($end.Index + $end.Length), "(?m)^---\s*$")
        if ($second.Success) {
            $bodyStart = $end.Index + $end.Length + $second.Index + $second.Length
            $body = $readmeContent.Substring($bodyStart).TrimStart("`r", "`n")
        }
    }
}
$spaceHeader = @"
---
title: VNExtract
emoji: 📄
colorFrom: teal
colorTo: emerald
sdk: gradio
sdk_version: 5.49.1
python_version: 3.10.13
app_file: deploy/hf_space_app.py
---

"@

$runId = [guid]::NewGuid().ToString("N")
$tmpWorktree = Join-Path ([System.IO.Path]::GetTempPath()) ("vnextract_hf_stage_" + $runId)
$tmpBranch = "vnextract-hf-tmp-" + $runId.Substring(0, 12)
$pushed = $false

try {
    # Stage the orphan deployment commit in a temporary worktree so main, its
    # working tree, and local model weights are never mutated or risked on failure.
    git worktree add --detach $tmpWorktree HEAD
    if ($LASTEXITCODE -ne 0) { throw "Could not create temporary staging worktree at $tmpWorktree." }

    Push-Location $tmpWorktree
    $pushed = $true

    git checkout --orphan $tmpBranch
    if ($LASTEXITCODE -ne 0) { throw "Could not create orphan staging branch $tmpBranch." }

    git lfs install --local
    if ($LASTEXITCODE -ne 0) { throw "git lfs install --local failed." }
    git lfs track "models/**/*.safetensors" "models/**/*.bin" "models/**/*.pth" "*.png" "*.jpg" "*.jpeg"
    if ($LASTEXITCODE -ne 0) { throw "Could not configure Git LFS patterns." }

    [System.IO.File]::WriteAllText((Join-Path $tmpWorktree "README.md"), $spaceHeader + $body, [System.Text.UTF8Encoding]::new($false))
    Copy-Item -LiteralPath (Join-Path $tmpWorktree "deploy/requirements-zerogpu.txt") -Destination (Join-Path $tmpWorktree "requirements.txt") -Force

    New-Item -ItemType Directory -Force -Path (Join-Path $tmpWorktree "models") | Out-Null
    Copy-Item -LiteralPath (Join-Path $repoRoot "models/layoutlmv3_all_in_one") -Destination (Join-Path $tmpWorktree "models/layoutlmv3_all_in_one") -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $repoRoot "models/vietocr") -Destination (Join-Path $tmpWorktree "models/vietocr") -Recurse -Force

    git add -A
    if ($LASTEXITCODE -ne 0) { throw "git add -A failed in staging worktree." }
    git rm -r --cached --ignore-unmatch `
        inference/results `
        inference/real_invoices `
        inference/tmp `
        inference/web_app/extracted_json `
        inference/web_app/static/mau_hoa_don.png `
        extracted_json `
        data `
        pilot `
        docs/screenshots `
        docs/workspace `
        docs/archive `
        scratch `
        synthetic_invoices `
        credentials_tokens `
        '*.db' `
        '**/*.db'
    git add -f .gitattributes README.md requirements.txt deploy/hf_space_app.py deploy/requirements-zerogpu.txt
    if ($LASTEXITCODE -ne 0) { throw "Could not stage core Space application files." }
    git add -f models/layoutlmv3_all_in_one models/vietocr
    if ($LASTEXITCODE -ne 0) { throw "Could not stage the Gradio app and LFS artifacts." }

    git commit -m "Package VNExtract Gradio ZeroGPU Space"
    if ($LASTEXITCODE -ne 0) { throw "Could not commit the Gradio Space branch." }

    $commitSha = (git rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $commitSha) { throw "Could not resolve staged commit SHA." }

    Pop-Location
    $pushed = $false

    # Move the target branch only after the orphan commit has succeeded cleanly.
    git branch -f $Branch $commitSha
    if ($LASTEXITCODE -ne 0) { throw "Could not update branch $Branch to $commitSha." }

    $hfUrl = "https://huggingface.co/spaces/$HfUser/$SpaceName"
    $remotes = git remote
    if ($remotes -contains "hf") { git remote set-url hf $hfUrl }
    else { git remote add hf $hfUrl }
    if ($LASTEXITCODE -ne 0) { throw "Could not configure the Hugging Face remote." }

    Write-Host "`n[OK] Branch '$Branch' is ready for a Gradio Space with ZeroGPU selected in Space Settings." -ForegroundColor Green
    Write-Host "     Review the branch, then push with: git push hf $Branch`:main --force" -ForegroundColor Yellow
}
finally {
    $ErrorActionPreference = "Continue"
    if ($pushed) {
        Pop-Location
    }
    Set-Location $repoRoot
    if (Test-Path $tmpWorktree) {
        git worktree remove --force $tmpWorktree 2>$null | Out-Null
        if (Test-Path $tmpWorktree) {
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $tmpWorktree
        }
    }
    git worktree prune 2>$null | Out-Null
    git show-ref --verify --quiet "refs/heads/$tmpBranch"
    if ($LASTEXITCODE -eq 0) {
        git branch -D $tmpBranch 2>$null | Out-Null
    }
}
