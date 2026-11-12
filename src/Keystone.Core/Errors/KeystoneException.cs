namespace Keystone.Core.Errors;

/// <summary>
/// 框架级异常，携带稳定、机器可读的错误码。
/// 错误码取自 <see cref="ErrorCode"/> 码表（M6，doc 12 §8），并与
/// <see cref="Contracts.TaskResult.ErrorCode"/> 对齐（doc 06 §1）；
/// 未显式指定错误码的构造重载统一回退到 <see cref="GenericCode"/>。
/// 实现方不得依赖消息文本做控制流判断。
/// </summary>
public class KeystoneException : Exception
{
    /// <summary>标准构造函数使用的通用回退错误码（CA1032），取值 <see cref="ErrorCode.Generic"/>。</summary>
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

    /// <summary>取自 <see cref="ErrorCode"/> 码表的稳定、机器可读错误码。</summary>
    public string Code { get; }
}
