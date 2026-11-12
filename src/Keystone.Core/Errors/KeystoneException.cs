namespace Keystone.Core.Errors;

/// <summary>
/// Framework-level exception carrying a stable, machine-readable error code.
/// Codes come from the <see cref="ErrorCode"/> catalog (M6, doc 12 §8) and align with
/// <see cref="Contracts.TaskResult.ErrorCode"/> (doc 06 §1);
/// implementers must not rely on message text for control flow.
/// </summary>
public class KeystoneException : Exception
{
    /// <summary>Generic fallback code for the standard constructors (CA1032).</summary>
    public const string GenericCode = ErrorCode.Generic;

    /// <summary>用默认错误码与默认消息构造异常。</summary>
    public KeystoneException()
        : this(GenericCode, "Keystone framework error.")
    {
    }

    /// <summary>用默认错误码构造异常。</summary>
    /// <param name="message">异常消息。</param>
    public KeystoneException(string message)
        : this(GenericCode, message)
    {
    }

    /// <summary>用默认错误码构造异常并保留内层异常。</summary>
    /// <param name="message">异常消息。</param>
    /// <param name="innerException">内层异常。</param>
    public KeystoneException(string message, Exception innerException)
        : this(GenericCode, message, innerException)
    {
    }

    /// <summary>用指定错误码构造异常。</summary>
    /// <param name="code">错误码（取值见 ErrorCode 码表）。</param>
    /// <param name="message">异常消息。</param>
    public KeystoneException(string code, string message)
        : base(message)
    {
        Code = code;
    }

    /// <summary>用指定错误码构造异常并保留内层异常。</summary>
    /// <param name="code">错误码（取值见 ErrorCode 码表）。</param>
    /// <param name="message">异常消息。</param>
    /// <param name="innerException">内层异常。</param>
    public KeystoneException(string code, string message, Exception innerException)
        : base(message, innerException)
    {
        Code = code;
    }

    /// <summary>Stable machine-readable error code from the <see cref="ErrorCode"/> catalog.</summary>
    public string Code { get; }
}
