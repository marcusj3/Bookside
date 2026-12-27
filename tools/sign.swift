// Run with swift tools/sign.swift init to create the key once on the publishing Mac.
// Subsequent runs take a ZIP and version, and write beta.json to stdout.
import Foundation
import Security
import CryptoKit

let args = CommandLine.arguments
let tag = Data("com.marcusj3.bookside.beta.v1".utf8)
let query: [CFString:Any] = [
  kSecClass:kSecClassKey, kSecAttrApplicationTag:tag,
  kSecAttrKeyType:kSecAttrKeyTypeECSECPrimeRandom, kSecReturnRef:true
]
var result: CFTypeRef?
var error: Unmanaged<CFError>?
let status = SecItemCopyMatching(query as CFDictionary, &result)
let key: SecKey
if status == errSecSuccess {
    key = result as! SecKey
} else if status == errSecItemNotFound && args.count == 2 && args[1] == "init" {
    let config: [CFString:Any] = [
      kSecAttrKeyType:kSecAttrKeyTypeECSECPrimeRandom, kSecAttrKeySizeInBits:256,
      kSecPrivateKeyAttrs:[
        kSecAttrIsPermanent:true, kSecAttrApplicationTag:tag,
        kSecAttrLabel:"Bookside beta release signing", kSecAttrIsExtractable:false
      ] as [CFString:Any]
    ]
    guard let created = SecKeyCreateRandomKey(config as CFDictionary,&error) else {
        fatalError("Cannot create signing key")
    }
    key = created
} else {
    fatalError("Signing key unavailable: \(status)")
}
let raw = SecKeyCopyExternalRepresentation(SecKeyCopyPublicKey(key)!, &error)! as Data
let publicKey = try P256.Signing.PublicKey(x963Representation:raw)
if args.count == 2 && args[1] == "init" {
    print(publicKey.pemRepresentation)
} else {
    guard args.count == 3 else { fatalError("Expected ZIP and version") }
    let zip = try Data(contentsOf:URL(fileURLWithPath:args[1]))
    let digest = SHA256.hash(data:zip).map { String(format:"%02x",$0) }.joined()
    let message = Data("Bookside/beta/\(args[2])/\(digest)".utf8)
    guard let signature = SecKeyCreateSignature(key,.ecdsaSignatureMessageX962SHA256,message as CFData,&error) else {
        fatalError("Signing failed")
    }
    let record = ["version":args[2],"sha256":digest,"signature":(signature as Data).base64EncodedString()]
    print(String(decoding:try JSONEncoder().encode(record),as:UTF8.self))
}
