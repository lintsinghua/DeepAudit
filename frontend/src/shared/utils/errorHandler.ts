/**
 * 错误处理模块
 * 提供统一的错误处理和用户反馈机制
 */

import i18n from "@/i18n";
import { toast } from 'sonner';
import { logger, LogCategory } from './logger';
import { sanitizeLogData } from './logRedaction';

export enum ErrorType {
  NETWORK = 'NETWORK',
  API = 'API',
  VALIDATION = 'VALIDATION',
  AUTHENTICATION = 'AUTHENTICATION',
  AUTHORIZATION = 'AUTHORIZATION',
  NOT_FOUND = 'NOT_FOUND',
  TIMEOUT = 'TIMEOUT',
  UNKNOWN = 'UNKNOWN',
}

export interface AppError {
  type: ErrorType;
  message: string;
  originalError?: any;
  code?: string | number;
  details?: any;
  timestamp: number;
}

class ErrorHandler {
  /**
   * 处理错误并显示用户友好的提示
   */
  handle(error: any, context?: string): AppError {
    const appError = this.logError(error, context);
    this.showErrorToast(appError, context);
    return appError;
  }

  private logError(error: any, context?: string): AppError {
    const parsed = this.parseError(error);
    const http = error?.isAxiosError || error?.response;
    logger.error(
      LogCategory.SYSTEM,
      `${context ? `[${context}] ` : ''}${http ? error.message || parsed.type : parsed.message}`,
      { type: parsed.type, code: parsed.code, error: sanitizeLogData(error) },
      http ? undefined : error?.stack
    );
    return parsed;
  }

  /**
   * 解析错误对象
   */
  private parseError(error: any): AppError {
    const timestamp = Date.now();

    // Axios错误
    if (error?.isAxiosError || error?.response) {
      return this.parseAxiosError(error, timestamp);
    }

    // Fetch错误
    if (error instanceof TypeError && error.message.includes('fetch')) {
      return {
        type: ErrorType.NETWORK,
        message: i18n.t("common:networkConnectionFailedCheckYourNetworkSettings"),
        originalError: error,
        timestamp,
      };
    }

    // 自定义AppError
    if (error?.type && Object.values(ErrorType).includes(error.type)) {
      return { ...error, timestamp };
    }

    // 标准Error对象
    if (error instanceof Error) {
      return {
        type: ErrorType.UNKNOWN,
        message: error.message || i18n.t("common:anUnknownErrorOccurred"),
        originalError: error,
        timestamp,
      };
    }

    // 其他类型
    return {
      type: ErrorType.UNKNOWN,
      message: typeof error === 'string' ? error : i18n.t("common:anUnknownErrorOccurred"),
      originalError: error,
      timestamp,
    };
  }

  /**
   * 解析Axios错误
   */
  private parseAxiosError(error: any, timestamp: number): AppError {
    const response = error.response;
    const status = response?.status;

    // 网络错误
    if (!response) {
      return {
        type: ErrorType.NETWORK,
        message: i18n.t("common:networkRequestFailedCheckYourConnection"),
        originalError: error,
        timestamp,
      };
    }

    // 根据状态码分类
    switch (status) {
      case 400:
        return {
          type: ErrorType.VALIDATION,
          message: response.data?.message || i18n.t("common:invalidRequestParameters"),
          code: status,
          details: response.data,
          originalError: error,
          timestamp,
        };

      case 401:
        return {
          type: ErrorType.AUTHENTICATION,
          message: i18n.t("common:yourSessionIsMissingOrHasExpiredSignIn"),
          code: status,
          originalError: error,
          timestamp,
        };

      case 403:
        return {
          type: ErrorType.AUTHORIZATION,
          message: i18n.t("common:youDoNotHavePermissionToPerformThisAction"),
          code: status,
          originalError: error,
          timestamp,
        };

      case 404:
        return {
          type: ErrorType.NOT_FOUND,
          message: i18n.t("common:resourceNotFound"),
          code: status,
          originalError: error,
          timestamp,
        };

      case 408:
      case 504:
        return {
          type: ErrorType.TIMEOUT,
          message: i18n.t("common:requestTimedOutTryAgainLater"),
          code: status,
          originalError: error,
          timestamp,
        };

      case 500:
      case 502:
      case 503:
        return {
          type: ErrorType.API,
          message: i18n.t("common:serverErrorTryAgainLater"),
          code: status,
          details: response.data,
          originalError: error,
          timestamp,
        };

      default:
        return {
          type: ErrorType.API,
          message: response.data?.message || i18n.t("common:requestFailed", { status }),
          code: status,
          details: response.data,
          originalError: error,
          timestamp,
        };
    }
  }

  /**
   * 显示错误提示
   */
  private showErrorToast(error: AppError, context?: string) {
    const title = context || this.getErrorTitle(error.type);
    
    toast.error(title, {
      description: error.message,
      duration: 5000,
      action: error.code ? {
        label: i18n.t("common:viewDetails"),
        onClick: () => this.showErrorDetails(error),
      } : undefined,
    });
  }

  /**
   * 获取错误标题
   */
  private getErrorTitle(type: ErrorType): string {
    const titles = {
      [ErrorType.NETWORK]: i18n.t("common:networkError"),
      [ErrorType.API]: i18n.t("common:apiError"),
      [ErrorType.VALIDATION]: i18n.t("common:validationError"),
      [ErrorType.AUTHENTICATION]: i18n.t("common:authenticationError"),
      [ErrorType.AUTHORIZATION]: i18n.t("common:permissionDenied"),
      [ErrorType.NOT_FOUND]: i18n.t("common:notFoundTitle"),
      [ErrorType.TIMEOUT]: i18n.t("common:requestTimeout"),
      [ErrorType.UNKNOWN]: i18n.t("common:unknownError"),
    };
    return titles[type];
  }

  /**
   * 显示错误详情
   */
  private showErrorDetails(error: AppError) {
    console.group('Error details');
    console.log('类型:', error.type);
    console.log('消息:', sanitizeLogData(error.message));
    console.log('代码:', error.code);
    console.log('时间:', new Date(error.timestamp).toLocaleString());
    if (error.details && !error.originalError?.response) {
      console.log('详情:', sanitizeLogData(error.details));
    }
    if (error.originalError) {
      console.log('原始错误:', sanitizeLogData(error.originalError));
    }
    console.groupEnd();
  }

  /**
   * 创建错误
   */
  createError(type: ErrorType, message: string, details?: any): AppError {
    return {
      type,
      message,
      details,
      timestamp: Date.now(),
    };
  }

  /**
   * 异步函数错误包装器
   */
  async wrap<T>(
    fn: () => Promise<T>,
    context?: string,
    options?: {
      silent?: boolean;
      fallback?: T;
    }
  ): Promise<T | undefined> {
    try {
      return await fn();
    } catch (error) {
      if (!options?.silent) {
        this.handle(error, context);
      } else {
        this.logError(error, context);
      }
      return options?.fallback;
    }
  }

  /**
   * 同步函数错误包装器
   */
  wrapSync<T>(
    fn: () => T,
    context?: string,
    options?: {
      silent?: boolean;
      fallback?: T;
    }
  ): T | undefined {
    try {
      return fn();
    } catch (error) {
      if (!options?.silent) {
        this.handle(error, context);
      } else {
        this.logError(error, context);
      }
      return options?.fallback;
    }
  }
}

// 导出单例
export const errorHandler = new ErrorHandler();

// 便捷函数
export const handleError = (error: any, context?: string) => errorHandler.handle(error, context);
export const wrapAsync = <T>(fn: () => Promise<T>, context?: string, options?: any) => 
  errorHandler.wrap(fn, context, options);
export const wrapSync = <T>(fn: () => T, context?: string, options?: any) => 
  errorHandler.wrapSync(fn, context, options);
