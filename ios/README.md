# Disposable iOS archive fixture

Use project `MRKFixture.xcodeproj`, shared scheme `MRKFixture`, and configuration
`Release`. Its explicit Bundle ID is `io.github.apdelrahman1911.mrksandbox0213`.
This is separate from the Android fixture at the repository root.

The credential-free GitHub Actions workflow resolves the target build settings,
creates an unsigned device archive, and checks the Bundle ID in the compiled
app and archive metadata. It uses the same pinned Xcode as the Mobile Release Kit
iOS workflows.

For distribution testing, enable this explicit Bundle ID on the Apple Developer
team that owns the test application. Create an iOS **App Store Connect**
distribution profile for the ID with the same **Apple Distribution** certificate
that will be imported from the signing PKCS #12 file. Configure the issuing team
and reviewed identity in the fixture before enabling signing. The app target
already reads Team ID, signing style, certificate identity, and profile specifier
from the Mobile Release Kit archive settings. Its saved identity remains
`unverified` until the Apple identity and approval details are available.

Place the signing material only in the sandbox repository's `mobile-candidate`
environment secrets:

- `MOBILE_RELEASE_APPLE_DISTRIBUTION_P12_BASE64`
- `MOBILE_RELEASE_APPLE_DISTRIBUTION_P12_PASSWORD`
- `MOBILE_RELEASE_APPLE_PROVISIONING_PROFILE_BASE64`

The fixture started from `tests/fixtures/macos_ios_journey` in Mobile Release Kit
source revision `4e821384cd912562dd5e30b195e87c113bd2d09f`.
