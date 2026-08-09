import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../config/api_config.dart';

class AIChatResponse {
  final bool success;
  final String message;
  final String? conversationId;
  final List<String> errors;

  const AIChatResponse({
    required this.success,
    required this.message,
    this.conversationId,
    this.errors = const [],
  });

  factory AIChatResponse.fromJson(Map<String, dynamic> json) {
    return AIChatResponse(
      success: json['success'] == true,
      message: json['message']?.toString() ?? '',
      conversationId: json['conversation_id']?.toString(),
      errors: json['errors'] is List
          ? List<String>.from(
              (json['errors'] as List).map(
                (e) => e.toString(),
              ),
            )
          : const [],
    );
  }
}

class AIChatService {
  final FlutterSecureStorage _storage =
      const FlutterSecureStorage();

  Future<AIChatResponse> sendMessage({
    required String message,
    String? conversationId,
    String? currentScreen,
  }) async {
    final token = await _storage.read(
      key: 'access_token',
    );

    if (token == null || token.isEmpty) {
      return const AIChatResponse(
        success: false,
        message: 'Authentication token not found.',
      );
    }

    try {
      final response = await http.post(
        Uri.parse(
          '${ApiConfig.baseUrl}/api/ai/chat/',
        ),
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer $token',
        },
        body: jsonEncode({
          'message': message,
          'conversation_id': conversationId,
          'current_screen': currentScreen,
        }),
      );

      final Map<String, dynamic> data =
          jsonDecode(response.body);

      final result = AIChatResponse.fromJson(data);

      if (response.statusCode >= 200 &&
          response.statusCode < 300) {
        return result;
      }

      return AIChatResponse(
        success: false,
        message: result.message.isNotEmpty
            ? result.message
            : 'Unable to process your request.',
        conversationId: result.conversationId,
        errors: result.errors,
      );
    } catch (e) {
      return AIChatResponse(
        success: false,
        message: 'Something went wrong. Please try again.',
        errors: [e.toString()],
      );
    }
  }
}