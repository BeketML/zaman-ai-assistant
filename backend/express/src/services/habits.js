const AWS = require('aws-sdk');
const config = require('../config.js');

// Configure AWS
AWS.config.update({
  accessKeyId: config.aws.accessKeyId,
  secretAccessKey: config.aws.secretAccessKey,
  region: config.aws.region
});

const dynamodb = new AWS.DynamoDB.DocumentClient();

class HabitsService {
  constructor() {
    this.tableName = config.dynamodb.userHabitsTableName;
  }

  // Create a new habit
  async createHabit(habitData) {
    const params = {
      TableName: this.tableName,
      Item: {
        habit_id: habitData.habit_id,
        user_id: habitData.user_id,
        timestamp: habitData.timestamp || Date.now(),
        habit_description: habitData.habit_description,
        last_updated: habitData.last_updated || null,
        status: habitData.status || 'active'
      }
    };

    try {
      await dynamodb.put(params).promise();
      return { success: true, data: params.Item };
    } catch (error) {
      throw new Error(`Failed to create habit: ${error.message}`);
    }
  }

  // Get habit by habit_id
  async getHabit(habitId) {
    const params = {
      TableName: this.tableName,
      Key: {
        habit_id: habitId
      }
    };

    try {
      const result = await dynamodb.get(params).promise();
      return result.Item;
    } catch (error) {
      throw new Error(`Failed to get habit: ${error.message}`);
    }
  }

  // Get habits by user_id using scan
  async getHabitsByUserId(userId, limit = 50) {
    const params = {
      TableName: this.tableName,
      FilterExpression: 'user_id = :userId',
      ExpressionAttributeValues: {
        ':userId': userId
      },
      Limit: limit
    };

    try {
      const result = await dynamodb.scan(params).promise();
      
      // Sort by timestamp descending (newest first)
      const sortedItems = result.Items.sort((a, b) => (b.timestamp || 0) - (a.timestamp || 0));
      
      return sortedItems;
    } catch (error) {
      throw new Error(`Failed to get habits by user: ${error.message}`);
    }
  }

  // Update habit
  async updateHabit(habitId, updateData) {
    const updateExpression = [];
    const expressionAttributeNames = {};
    const expressionAttributeValues = {};

    // Build update expression dynamically
    Object.keys(updateData).forEach((key, index) => {
      if (key !== 'habit_id') { // Don't allow updating habit_id
        updateExpression.push(`#${key} = :val${index}`);
        expressionAttributeNames[`#${key}`] = key;
        expressionAttributeValues[`:val${index}`] = updateData[key];
      }
    });

    updateExpression.push('#updated_at = :updatedAt');
    expressionAttributeNames['#updated_at'] = 'updated_at';
    expressionAttributeValues[':updatedAt'] = new Date().toISOString();

    const params = {
      TableName: this.tableName,
      Key: {
        habit_id: habitId
      },
      UpdateExpression: `SET ${updateExpression.join(', ')}`,
      ExpressionAttributeNames: expressionAttributeNames,
      ExpressionAttributeValues: expressionAttributeValues,
      ReturnValues: 'ALL_NEW'
    };

    try {
      const result = await dynamodb.update(params).promise();
      return result.Attributes;
    } catch (error) {
      throw new Error(`Failed to update habit: ${error.message}`);
    }
  }

  // Delete habit
  async deleteHabit(habitId) {
    const params = {
      TableName: this.tableName,
      Key: {
        habit_id: habitId
      }
    };

    try {
      await dynamodb.delete(params).promise();
      return { success: true, message: 'Habit deleted successfully' };
    } catch (error) {
      throw new Error(`Failed to delete habit: ${error.message}`);
    }
  }

  // Get all habits (with pagination)
  async getAllHabits(limit = 50, lastEvaluatedKey = null) {
    const params = {
      TableName: this.tableName,
      Limit: limit
    };

    if (lastEvaluatedKey) {
      params.ExclusiveStartKey = lastEvaluatedKey;
    }

    try {
      const result = await dynamodb.scan(params).promise();
      return {
        items: result.Items,
        lastEvaluatedKey: result.LastEvaluatedKey,
        count: result.Count
      };
    } catch (error) {
      throw new Error(`Failed to get all habits: ${error.message}`);
    }
  }
}

module.exports = new HabitsService();
