#!/usr/bin/env sh
# Installiert das CI-Serialisierungs-Pre-Push-Hook (HOM-2648)
set -eu

repo_dir="$(cd "$(dirname "$0")/.." && pwd)"
hook="${repo_dir}/.githooks/pre-push"

if [ ! -f "$hook" ]; then
    echo "❌ Hook nicht gefunden: $hook"
    echo "   Stelle sicher, dass .githooks/pre-push existiert."
    exit 1
fi

chmod +x "$hook"
git config core.hooksPath .githooks

echo "✅ Pre-push-Hook installiert (core.hooksPath = .githooks)"
echo "   Repository: $(basename "$repo_dir")"
echo ""
echo "📋 Konfiguriere Woodpecker-Credentials:"
echo "   export WOODPECKER_URL=https://woodpecker.example.com"
echo "   export WOODPECKER_TOKEN=your_token"
echo "   — oder —"
echo "   cat > ~/.woodpecker-credentials << 'EOF'"
echo "   WOODPECKER_URL=https://woodpecker.example.com"
echo "   WOODPECKER_TOKEN=your_token"
echo "   EOF"
