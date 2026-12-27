# Building the position helper

Use .NET SDK 10 and set LIBATION_DIR to the extracted usr/lib/libation directory from the Linux 14.3.4 package pinned in us_setup.py. Run `sh progress/build.sh` from the repository root. The build references the local assemblies, has no NuGet sources, and runs synthetic conflict tests before copying progress.dll. Review the helper and update the pinned helper, worker and installer hashes and worker byte count together before packaging.

The system service runs this managed entry point using Libation’s self-contained .NET apphost in a private temporary extraction. The assembly name matches the runtime’s expected entry point. The original package stays unchanged. Reads use a fixed READ action and ASIN. Successful reads return only position, runtime and update time in milliseconds. Writes take ASIN, position, runtime and start time in milliseconds and return only a status. SAVE permits an intentional rewind after a verified read. Legacy writes retain the further-ahead check. The test mode never contacts Audible.

Position requests follow the [Unabridged position interface](https://github.com/hk-vk/unabridged/blob/main/crates/audible/src/api/position.rs). Authentication and account persistence use the pinned Libation libraries. Do not copy real accounts into test fixtures.
