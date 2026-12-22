#!/usr/bin/env bash
set -euo pipefail
[[ "$GITHUB_REF" == refs/heads/main ]]
[[ "$TAG" =~ ^preview-v[0-9]+[.][0-9]+[.][0-9]+$ ]]
[[ "$DRAFT_ID" =~ ^[1-9][0-9]*$ ]]
version=${TAG#preview-v}
stable=$(gh api "repos/$GITHUB_REPOSITORY/releases/latest" --jq .tag_name)
[[ "$stable" =~ ^v[0-9]+[.][0-9]+[.][0-9]+$ ]]
test "$stable" = "$EXPECTED_STABLE"
test "$stable" = "v$(jq -er .version releases/latest.json)"
dpkg --compare-versions "$version" gt "${stable#v}"
test ! -e "releases/$version.json"

# The GitHub App event supplies the hashes independently of the draft assets.
cd "$RUNNER_TEMP"
gh api "repos/$GITHUB_REPOSITORY/releases/$DRAFT_ID" > draft.json
jq -e --arg tag "$TAG" '
  .draft and .prerelease and .tag_name == $tag and
  .author.login == "agentforce-vibes-release-publisher[bot]" and
  (.assets | length == 5)' draft.json
mkdir preview
for target in darwin-arm64 darwin-x64 linux-arm64 linux-x64 win32-x64; do
  file="salesforce-commerce-vibes-$target-$version.vsix"
  id=$(jq -er --arg file "$file" '.assets[] | select(.name == $file and .state == "uploaded") | .id' draft.json)
  [[ "$id" =~ ^[1-9][0-9]*$ ]]
  gh api "repos/$GITHUB_REPOSITORY/releases/assets/$id" -H "Accept: application/octet-stream" > "preview/$file"
done
python3 "$GITHUB_WORKSPACE/.github/scripts/check-vsix.py" preview "$version" preview
echo "Verified all five Preview files. Stable is $stable." >> "$GITHUB_STEP_SUMMARY"
echo "stable=$stable" >> "$GITHUB_OUTPUT"
