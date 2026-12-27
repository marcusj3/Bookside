#!/bin/sh
set -eu
cd "$(dirname "$0")"
: "${LIBATION_DIR:?Set LIBATION_DIR to the extracted pinned Libation directory}"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 DOTNET_GENERATE_ASPNET_CERTIFICATE=false
dotnet build -c Release -p:UseSharedCompilation=false -p:LibationDir="$LIBATION_DIR" -o bin/test --source "$PWD"
DOTNET_ReadyToRun=0 dotnet bin/test/LibationCli.dll test
cp bin/test/LibationCli.dll ../progress.dll
